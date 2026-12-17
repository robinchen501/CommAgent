"""Single explicitly approved, user-selected Dot reply. No chat or clipboard access."""
import base64
import hashlib
import json
from concurrent.futures import Future
from dataclasses import dataclass, field
import re
import secrets
import threading
import time
from typing import Callable
import unicodedata

from .live_reply import Bridge
from .radio_tx import TxTrace, error_detail, prepare_turn
from .reply_gain import prepare_pcm, soften_pauses
from .reply_queue import ALL_VOICES, render

REVIEW_SECONDS = 90
MAX_PLAIN_TEXT = 1000
PTT_CHUNK_CHARS = 260


def group_name(value):
    """A single exact display name, never a keyword or wildcard."""
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value.encode('utf-8')) > 192
            or any(unicodedata.category(c)[0] == 'C' or c.isspace() and c != ' ' for c in value)):
        return None
    return value


def plain_text(value):
    """No generated edits: the preview and TTS must use the same selected words."""
    return (value if value == value.strip() and 1 <= len(value) <= MAX_PLAIN_TEXT
            and all(c == '\n' or unicodedata.category(c)[0] != 'C' for c in value) else None)


def split_for_ptt(text, chunk_chars=PTT_CHUNK_CHARS):
    """Split long replies into short sentence/clause chunks (~5-8s) to keep CommVMInputV1 xrun-free."""
    text = text.strip()
    if len(text) <= chunk_chars:
        return [text]
    chunks = []
    rest = text
    strong_breaks = '。！？；\n'
    soft_breaks = '，、,'
    while len(rest) > chunk_chars:
        window = rest[:chunk_chars]
        cut = max((window.rfind(ch) for ch in strong_breaks), default=-1)
        if cut < max(10, chunk_chars // 3):
            cut = max((window.rfind(ch) for ch in soft_breaks), default=-1)
        if cut >= max(10, chunk_chars // 3):
            piece = rest[:cut + 1].strip()
            rest = rest[cut + 1:].strip()
        else:
            piece = window.strip()
            rest = rest[chunk_chars:].strip()
        if piece:
            chunks.append(piece)
    if rest:
        chunks.append(rest)
    return chunks or [text]


def encoded(value):
    return base64.b64encode(value.encode('utf-8')).decode('ascii')


@dataclass
class Review:
    group: str
    nonce: str
    valid: Callable[[], bool]
    submitted: bool = False
    probe: Future = None
    sent_texts: set = field(default_factory=set)
    followup_count: int = 0


class ManualDotBridge(Bridge):
    """Never call native-chat sources. Final content is asserted by the operator."""

    def __init__(self, rt, stop, monitor, group, *, early_check=False, inbound=False, plan_hash=None):
        if not group_name(group):
            raise ValueError('missing unique Dot test group')
        super().__init__(rt, stop, monitor, dict(groups={}))
        self.inbound = inbound
        self.early_check = early_check and not inbound
        self.fingerprint = plan_hash
        self.allowed_group = group
        self.review = None
        self.announced = False
        self.pending_chunks = []
        self.chunk_worker = None

    def check_sources(self):
        if self.inbound or not self.fingerprint:
            return
        data = (self.rt / "reply-plan.json").read_bytes()
        if hashlib.sha256(data).hexdigest() != self.fingerprint:
            raise ValueError("binding changed")
        plan = json.loads(data)
        client = plan["clients"]["codex"]
        if not (all(plan.get(key) is True for key in ("enabled", "live", "persistentReplies"))
                and client.get("enabled") is True and client.get("dotMode") is True
                and plan["groups"]["codex"] == self.allowed_group
                and sum(g.strip().casefold() == self.allowed_group.casefold()
                        for g in plan["groups"].values()) == 1
                and plan["voice"] in ALL_VOICES
                and 120 <= plan["rate"] <= 240 and 20 <= plan["limit"] <= 1000):
            raise ValueError("invalid Dot settings")
        self.plan = plan

    def cancel(self):
        if self.review and self.review.probe:
            self.review.probe.cancel()
        if self.review is not None and self.announced:
            print('PTT_DOT_RESET:'+self.review.nonce, flush=True)
        self.review = None
        self.announced = False
        with self.lock:
            self.pending_chunks = []
        super().cancel()

    def begin(self, group, press):
        self.cancel()
        if (group != self.allowed_group or not press or press[0] != group
                or not press[1] or press[1] == '0' or time.monotonic() < self.until):
            return
        sid = press[1]
        token = self.monitor.reply_current(group, sid)
        if not token:
            return
        self.group = group
        epoch = self.generation
        self.deadline = time.monotonic() + 120

        def valid():
            return (not self.stop.is_set() and self.generation == epoch
                    and time.monotonic() < self.deadline
                    and self.monitor.reply_current(group, sid) is token)

        # Expose a diagnostic for this exact press without changing any check
        # or retaining other members' identifiers in logs.
        valid.source_loss = lambda: self.monitor.reply_loss(token)
        valid.floor = self.monitor.tx_floor(token, group)
        self.review = Review(group, secrets.token_hex(16), valid)
        # Only an isolated local reference. No reply text, touch or radio transmission.
        if self.early_check:
            valid.dot_started = time.monotonic()

            def check():
                if not valid():
                    raise RuntimeError('stopped')
                result = prepare_turn(self.rt, group, valid)
                if valid():
                    print(f'Dot 本地自检通过 · 按键后 {time.monotonic()-valid.dot_started:.2f} 秒', flush=True)
                return result

            self.review.probe = self.probes.submit(check)
        print('PTT_DOT_SOURCE:'+self.review.nonce, flush=True)

    def prepare(self, request):
        # No Codex/Antigravity prepare or chat fallback in this session.
        return

    def submitted(self, acknowledgment):
        turn = self.review
        if (self.inbound or not turn or turn.submitted or not turn.valid()
                or acknowledgment != 'dot-manual:'+turn.nonce):
            self.cancel()
            return
        turn.submitted = True
        self.deadline = time.monotonic() + REVIEW_SECONDS
        self.announced = True
        print(f'PTT_DOT_TURN:{turn.nonce}:{encoded(turn.group)}', flush=True)

    def command(self, message, group):
        """Called only from the live listener's idle App control path."""
        if self.inbound or not message:
            return
        if message.startswith('DOT_CANCEL:'):
            if self.review and message == 'DOT_CANCEL:'+self.review.nonce:
                self.cancel()
            return
        if message.startswith('DOT_PUSH:'):
            self._handle_proactive_push(message[len('DOT_PUSH:'):], group)
            return
        if not message.startswith('DOT_SEND:'):
            return
        turn = self.review
        parts = message.split(':', 3)
        if not turn or len(parts) != 4 or parts[1] != turn.nonce:
            return
        kind = parts[2]
        if kind not in ('final', 'followup'):
            self.cancel()
            return
        if kind == 'final':
            # Final is single-use; followup may append subsequent Dot bubbles for the same verified turn.
            if turn.sent_texts:
                return
            self.announced = False
        else:
            if not turn.sent_texts or turn.followup_count >= 3:
                return
        if not turn.submitted or group != turn.group or not turn.valid():
            self.cancel()
            return
        try:
            if len(parts[3]) > 8192:
                raise ValueError('too long')
            text = plain_text(base64.b64decode(parts[3], validate=True).decode('utf-8'))
            if text is None or len(text) > self.plan.get('limit', MAX_PLAIN_TEXT):
                raise ValueError('invalid selected text')
        except (ValueError, UnicodeError):
            print('Dot 回传已跳过 · 文本无效，不重发', flush=True)
            if kind == 'final':
                self.cancel()
            return
        if text in turn.sent_texts:
            return
        turn.sent_texts.add(text)
        if kind == 'followup':
            turn.followup_count += 1
            self.deadline = max(self.deadline, time.monotonic() + 45)

        valid = turn.valid

        def check_source():
            self.check_plan()
            if not valid() or turn.group != self.allowed_group:
                raise ValueError('Dot 来源群或本轮已经变化')

        def synth(chunk_text):
            raw = render(chunk_text, self.plan.get('voice', 'Tingting'), self.plan.get('rate', 180))
            if self.plan.get('soften') is True:
                raw = soften_pauses(raw)
            return prepare_pcm(raw)

        def work():
            stage = '开麦前：复核本轮来源'
            try:
                check_source()
                if kind == 'final' and turn.probe is not None:
                    print(f'Dot 收到最终回复 · 按键后 {time.monotonic()-valid.dot_started:.2f} 秒', flush=True)
                elif kind == 'followup':
                    print(f'Dot 收到第 {turn.followup_count + 1} 条后续回复 · 正在合成', flush=True)
                stage = '开麦前：本机合成'
                chunks = split_for_ptt(text)
                first_pcm = synth(chunks[0])
                rest_chunks = chunks[1:]
                if rest_chunks:
                    print(f'Dot 长回复已分为 {len(chunks)} 段边合成边播报（共 {len(text)} 字）', flush=True)
                stage = '开麦前：复核本轮来源'
                check_source()

                def synth_rest(reuse_prepared=None):
                    for extra in rest_chunks:
                        if not valid():
                            return
                        try:
                            check_source()
                            pcm = synth(extra)
                        except Exception:
                            return
                        with self.lock:
                            if valid():
                                self.pending_chunks.append((valid, check_source, pcm, turn.group, reuse_prepared))

                # If this is a follow-up bubble and a previous bubble is still transmitting or queued,
                # append directly to pending_chunks so it plays seamlessly right after.
                if kind == 'followup':
                    reuse = None
                    if turn.probe is not None and turn.probe.done() and not turn.probe.cancelled():
                        try:
                            reuse = turn.probe.result(timeout=0)
                        except Exception:
                            reuse = None
                    with self.lock:
                        still_playing = (
                            self.ready is not None
                            or bool(self.pending_chunks)
                            or self.until == float('inf')
                            or (self.chunk_worker is not None and self.chunk_worker.is_alive())
                        )
                        if valid() and still_playing:
                            self.pending_chunks.append((valid, check_source, first_pcm, turn.group, reuse))
                            if rest_chunks:
                                threading.Thread(target=synth_rest, args=(reuse,), daemon=True).start()
                            return
                # Same preflight and exclusive local capture as existing replies.
                # Never hold PTT or silence incoming events while just preparing.
                stage = '开麦前：本地录音自检'
                if kind == 'followup':
                    prepared = None
                    if turn.probe is not None and turn.probe.done() and not turn.probe.cancelled():
                        try:
                            prepared = turn.probe.result(timeout=0)
                        except Exception:
                            prepared = None
                    if prepared is None:
                        prepared = prepare_turn(self.rt, turn.group, valid)
                elif turn.probe is None:
                    prepared = prepare_turn(self.rt, turn.group, valid)
                else:
                    prepared = turn.probe.result(timeout=15)
                    check_source()
                    print(f'Dot 合成和自检完成 · 按键后 {time.monotonic()-valid.dot_started:.2f} 秒', flush=True)
                with self.lock:
                    if valid():
                        if kind == 'followup' and (self.ready is not None or self.pending_chunks or self.until == float('inf')):
                            self.pending_chunks.append((valid, check_source, first_pcm, turn.group, prepared))
                        else:
                            self.pending_chunks = []
                            self.ready = valid, check_source, first_pcm, prepared
                        if rest_chunks:
                            threading.Thread(target=synth_rest, args=(prepared,), daemon=True).start()
            except Exception as exc:
                print(f'Dot 回传已跳过 · {stage} · 未请求按键 · {error_detail(exc)} · 不重发', flush=True)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _handle_proactive_push(self, payload, group):
        """Opt-in proactive Dot reminder/push broadcast to the bound group when idle."""
        if self.inbound or not payload or group != self.allowed_group:
            return
        try:
            self.check_plan()
            client = (self.plan.get('clients') or {}).get('codex') or {}
            if client.get('dotProactive') is not True:
                return
            if len(payload) > 8192:
                raise ValueError('too long')
            text = plain_text(base64.b64decode(payload, validate=True).decode('utf-8'))
            if text is None or len(text) > self.plan.get('limit', MAX_PLAIN_TEXT):
                raise ValueError('invalid proactive text')
        except (ValueError, UnicodeError):
            print('Dot 主动提醒已跳过 · 配置未启用或文本无效', flush=True)
            return

        epoch = self.generation
        deadline = time.monotonic() + 75

        def valid():
            active_ok = (self.monitor.active_group_is(self.allowed_group)
                         if hasattr(self.monitor, 'active_group_is') else True)
            return (not self.stop.is_set() and self.generation == epoch
                    and time.monotonic() < deadline and active_ok)

        valid.source_loss = lambda: None
        valid.floor = None

        def check_source():
            self.check_plan()
            client = (self.plan.get('clients') or {}).get('codex') or {}
            if client.get('dotProactive') is not True or not valid():
                raise ValueError('Dot 主动提醒来源或群状态已变化')

        def synth(chunk_text):
            raw = render(chunk_text, self.plan.get('voice', 'Tingting'), self.plan.get('rate', 180))
            if self.plan.get('soften') is True:
                raw = soften_pauses(raw)
            return prepare_pcm(raw)

        def work():
            stage = '主动提醒：复核来源'
            try:
                check_source()
                print('Dot 收到主动提醒 · 正在合成播报', flush=True)
                stage = '主动提醒：本机合成'
                chunks = split_for_ptt(text)
                first_pcm = synth(chunks[0])
                rest_chunks = chunks[1:]
                stage = '主动提醒：本地录音自检'
                prepared = prepare_turn(self.rt, self.allowed_group, valid)
                check_source()

                def synth_rest():
                    for extra in rest_chunks:
                        if not valid():
                            return
                        try:
                            check_source()
                            pcm = synth(extra)
                        except Exception:
                            return
                        with self.lock:
                            if valid():
                                self.pending_chunks.append((valid, check_source, pcm, self.allowed_group, prepared))

                with self.lock:
                    if valid():
                        self.group = self.allowed_group
                        self.pending_chunks = []
                        self.ready = valid, check_source, first_pcm, prepared
                        if rest_chunks:
                            threading.Thread(target=synth_rest, daemon=True).start()
            except Exception as exc:
                print(f'Dot 主动提醒已跳过 · {stage} · 未请求按键 · {error_detail(exc)} · 不重发', flush=True)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def tx_trace(self, valid):
        return TxTrace(valid.source_loss, floor=valid.floor)

    def busy(self, group):
        if self.review and not self.review.valid():
            self.cancel()
        if super().busy(group):
            return True
        if self.chunk_worker and self.chunk_worker.is_alive():
            return True
        with self.lock:
            next_item = self.pending_chunks.pop(0) if self.pending_chunks else None
        if not next_item:
            return False
        valid, check_source, pcm, target_group, reuse_prepared = next_item
        if group != target_group or not valid():
            with self.lock:
                self.pending_chunks = []
            return False

        def prep_next():
            try:
                check_source()
                prepared = reuse_prepared if reuse_prepared is not None else prepare_turn(self.rt, target_group, valid)
                check_source()
                with self.lock:
                    if valid():
                        self.ready = valid, check_source, pcm, prepared
            except Exception as exc:
                with self.lock:
                    self.pending_chunks = []
                print(f'Dot 后续分段回传已跳过 · {error_detail(exc)} · 不重发', flush=True)

        self.chunk_worker = threading.Thread(target=prep_next, daemon=True)
        self.chunk_worker.start()
        return True

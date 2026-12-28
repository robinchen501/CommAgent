"""Opt-in group replies. Bind a fresh press, client, chat and final answer; never persist text."""
import base64
from contextlib import ExitStack
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from typing import Callable, NamedTuple, Optional
from uuid import UUID

from .radio_tx import TxTrace, controller, error_detail, needs_chunk_retry, transmit, prepare_turn
from .reply_gain import prepare_pcm, soften_pauses
from .reply_queue import ALL_VOICES, replies, render


def digest(text):
    return hashlib.sha256(text.strip().encode()).hexdigest()


CONFIRM_WINDOW = 5  # seconds to see the submitted input; long replies may still finish later


def fresh(row, submitted_at):
    raw = row.get('timestamp')
    if not isinstance(raw, str) or not raw.endswith('Z'):
        return False
    now = datetime.fromisoformat(raw[:-1] + '+00:00').timestamp()
    return submitted_at <= now <= submitted_at + CONFIRM_WINDOW


def follow(rows, expected, *, submitted_at=None, accepted=lambda: None):
    turn = final = None
    matched = False
    for row in rows:
        p = row['payload']
        kind = p.get('type')
        if row['type'] == 'event_msg':
            if kind == 'task_started':
                if turn or not p.get('turn_id'):
                    return
                turn = p['turn_id']
                if submitted_at is not None:
                    at = p.get('turn_attribution')
                    if (not fresh(row, submitted_at) or not isinstance(at, dict)
                            or at.get('turn_trigger') != 'composer' or at.get('turn_id') != turn
                            or at.get('root_turn_id') != turn or p.get('root_turn_id') != turn
                            or at.get('parent_turn_id') is not None or at.get('initiating_agent_path') is not None):
                        return
            elif kind in ('turn_aborted', 'error', 'task_failed', 'task_cancelled'):
                return
            elif kind == 'task_complete':
                if (matched and final and turn == p.get('turn_id') and p.get('last_agent_message') == final
                        and (submitted_at is None or p.get('root_turn_id') == turn
                             and p.get('status', 'completed') == 'completed' and not p.get('error'))):
                    return final
                return
        elif row['type'] == 'response_item' and kind == 'message':
            if p['role'] == 'user':
                if not turn:
                    print('回传跳过 · 未见新一轮开始，请等绑定聊天空闲后再提问', flush=True)
                    return
                if (matched or len(p['content']) != 1 or
                        (submitted_at is not None and not fresh(row, submitted_at))):
                    return
                item = p['content'][0]
                if item['type'] != 'input_text' or digest(item['text']) != expected:
                    return
                matched = True
                accepted()
            elif p['role'] == 'assistant' and p.get('phase') == 'final_answer':
                if not matched or final or len(p['content']) != 1:
                    return
                item = p['content'][0]
                if item['type'] != 'output_text':
                    return
                final = item['text']


class Cursor(NamedTuple):
    position: int
    device: int
    inode: int
    anchor: bytes

    @classmethod
    def at_end(cls, path):
        with path.open('rb') as f:
            return cls.mark(f)

    @classmethod
    def mark(cls, f):
        st = os.fstat(f.fileno())
        f.seek(max(0, st.st_size - 128))
        last = f.read(128)
        if f.tell() != st.st_size or (last and not last.endswith(b'\n')):
            raise ValueError('chat update in progress')
        return cls(st.st_size, st.st_dev, st.st_ino, last)

    def verify_file(self, f):
        st = os.fstat(f.fileno())
        if (st.st_dev, st.st_ino) != (self.device, self.inode) or st.st_size < self.position:
            raise ValueError('chat replaced')
        f.seek(self.position - len(self.anchor))
        if f.read(len(self.anchor)) != self.anchor:
            raise ValueError('chat rewritten')

    def verify(self, path):
        with path.open('rb') as f:
            self.verify_file(f)


def tail(path, cursor, valid, startup_deadline=lambda: float("inf")):
    mark = cursor.position
    with path.open('rb') as f:
        cursor.verify_file(f)
        f.seek(mark)
        warn_at = time.monotonic()+8
        while valid():
            if time.monotonic() >= startup_deadline():
                return
            if f.tell() == mark and time.monotonic() >= warn_at:
                print('回传等待 · 绑定聊天没有新增记录，请核对当前聊天与双向语音设置', flush=True)
                warn_at = float('inf')
            pos = f.tell()
            line = f.readline(2**22)
            if len(line) == 2**22:
                raise ValueError('oversized event')
            if not line.endswith(b'\n'):
                f.seek(pos)
                time.sleep(.25)
                continue
            yield json.loads(line)


def recent_codex_sources(limit=8):
    home = Path.home()/'.codex'
    sessions = (home/'sessions').resolve()
    result = {}
    try:
        with sqlite3.connect((home/'state_5.sqlite').as_uri()+'?mode=ro', uri=True, timeout=.1) as db:
            rows = db.execute(
                'select id, rollout_path from threads where archived=0 order by updated_at desc limit ?',
                (limit,),
            ).fetchall()
    except sqlite3.Error:
        return result
    for thread, raw_path in rows:
        try:
            path = Path(raw_path).resolve()
            if path.is_relative_to(sessions) and path.name.endswith('-'+thread+'.jsonl') and path.is_file():
                result[path] = Cursor.at_end(path)
        except OSError:
            continue
    return result


def _cursor_at(f, st, pos):
    anchor_len = min(128, pos)
    f.seek(pos - anchor_len)
    anchor = f.read(anchor_len)
    return Cursor(pos, st.st_dev, st.st_ino, anchor)


def follow_codex_auto(cursors, valid, expected, deadline, *, submitted_at=None, accepted=None):
    """Locate whichever local Codex rollout receives the exact submitted user_message."""
    tracked = {p: c.position for p, c in cursors.items()}
    while valid() and time.monotonic() < deadline:
        for p in recent_codex_sources(limit=4):
            if p not in tracked:
                tracked[p] = 0
        for path, pos in list(tracked.items()):
            try:
                with path.open('rb') as f:
                    st = os.fstat(f.fileno())
                    if st.st_size <= pos:
                        continue
                    f.seek(pos)
                    while True:
                        row_offset = f.tell()
                        raw = f.readline(2**21)
                        if not raw or not raw.endswith(b'\n'):
                            break
                        tracked[path] = f.tell()
                        try:
                            row = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if row.get('type') != 'event_msg':
                            continue
                        payload = row.get('payload') or {}
                        if payload.get('type') == 'user_message':
                            msg = payload.get('message')
                            if isinstance(msg, str) and digest(msg) == expected and (submitted_at is None or fresh(row, submitted_at)):
                                start_cur = _cursor_at(f, st, row_offset)
                                return follow(
                                    tail(path, start_cur, valid, lambda: float('inf')),
                                    expected, submitted_at=submitted_at, accepted=accepted,
                                )
            except OSError:
                continue
        time.sleep(.2)
    return None


def rollout(thread):
    home = Path.home()/'.codex'
    with sqlite3.connect((home/'state_5.sqlite').as_uri()+'?mode=ro', uri=True, timeout=.1) as db:
        path, = db.execute('select rollout_path from threads where id=? and archived=0',
                           (thread,)).fetchone()
    path = Path(path).resolve()
    if not path.is_relative_to((home/'sessions').resolve()) or not path.name.endswith('-'+thread+'.jsonl'):
        raise ValueError('unverified chat')
    return path


def transcript(client, chat):
    if client == 'codex':
        return rollout(chat)
    if client == 'antigravity':
        path = (Path.home()/'.gemini'/'antigravity'/'brain'/chat/
                '.system_generated'/'logs'/'transcript.jsonl')
        if path.resolve() == path and path.is_file():
            return path
    raise ValueError('unverified chat')


def recent_antigravity_sources(limit=8):
    root = Path.home()/'.gemini'/'antigravity'/'brain'
    if not root.is_dir():
        return {}
    candidates = []
    for p in root.glob('*/.system_generated/logs/transcript.jsonl'):
        try:
            st = p.stat()
            if p.resolve() == p and p.is_file():
                candidates.append((st.st_mtime, p))
        except OSError:
            continue
    candidates.sort(reverse=True)
    result = {}
    for _, p in candidates[:limit]:
        try:
            result[p] = Cursor.at_end(p)
        except OSError:
            continue
    return result


def follow_antigravity_auto(cursors, valid, expected, deadline, submitted_at):
    """Locate whichever local Antigravity transcript receives the exact submitted USER_INPUT."""
    root = Path.home()/'.gemini'/'antigravity'/'brain'
    tracked = {p: c.position for p, c in cursors.items()}
    while valid() and time.monotonic() < deadline:
        if root.is_dir():
            for p in root.glob('*/.system_generated/logs/transcript.jsonl'):
                if p not in tracked:
                    try:
                        if p.resolve() == p and p.is_file() and time.time() - p.stat().st_mtime < 30:
                            tracked[p] = 0
                    except OSError:
                        pass
        for path, pos in list(tracked.items()):
            try:
                with path.open('rb') as f:
                    st = os.fstat(f.fileno())
                    if st.st_size <= pos:
                        continue
                    f.seek(pos)
                    while True:
                        row_offset = f.tell()
                        raw = f.readline(2**21)
                        if not raw or not raw.endswith(b'\n'):
                            break
                        tracked[path] = f.tell()
                        try:
                            row = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if (row.get('type') == 'USER_INPUT' and row.get('source') == 'USER_EXPLICIT'
                                and row.get('status') == 'DONE' and type(row.get('step_index')) is int):
                            match = re.fullmatch(
                                r'<USER_REQUEST>(.*?)</USER_REQUEST>(?:\s*<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>)?\s*',
                                row.get('content', ''), re.DOTALL)
                            if match and digest(match[1]) == expected:
                                if path not in cursors:
                                    stamp = row.get('created_at')
                                    if not isinstance(stamp, str) or not stamp.endswith('Z'):
                                        continue
                                    created = datetime.fromisoformat(stamp[:-1] + '+00:00').timestamp()
                                    if not int(submitted_at) - 1 <= created <= submitted_at + 30:
                                        continue
                                else:
                                    cursors[path].verify_file(f)
                                start_cur = _cursor_at(f, st, row_offset)
                                return path, start_cur
            except OSError:
                continue
        time.sleep(.2)
    return None


def follow_antigravity(path, cursor, valid, expected):
    """Follow contiguous model steps. Never render tool arguments or results."""
    rows = tail(path, cursor, valid)
    try:
        user = next(rows, None)
        if (not user or user.get('type') != 'USER_INPUT' or user.get('source') != 'USER_EXPLICIT'
                or user.get('status') != 'DONE' or type(user.get('step_index')) is not int):
            return
        match = re.fullmatch(r'<USER_REQUEST>(.*?)</USER_REQUEST>(?:\s*<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>)?\s*',
                             user.get('content', ''), re.DOTALL)
        if not match or digest(match[1]) != expected:
            return
        seen = [user]
        pending = 0
        for step in range(1, 129):
            final = next(rows, None)
            if (not final or final.get('source') != 'MODEL'
                    or type(final.get('step_index')) is not int
                    or final['step_index'] != user['step_index'] + step):
                return
            seen.append(final)
            if pending:
                if (final.get('type') != 'GENERIC' or final.get('tool_calls')
                        or final.get('status') not in ('DONE', 'RUNNING')):
                    return
                pending -= 1
                continue
            if final.get('type') != 'PLANNER_RESPONSE' or final.get('status') != 'DONE':
                return
            calls = final.get('tool_calls')
            if calls:
                if (not isinstance(calls, list) or final.get('content')
                        or not all(isinstance(c, dict) and isinstance(c.get('name'), str)
                                   and c['name'] for c in calls)):
                    return
                if step == 1:
                    print('反重力正在调用工具 · 等待本轮最终正文', flush=True)
                pending = len(calls)
                continue
            if (final.get('is_final', True) is not True
                    or final.get('phase', 'final_answer') != 'final_answer'
                    or not isinstance(final.get('content'), str) or not final['content'].strip()):
                return
            break
        else:
            return
        snapshot = Cursor.at_end(path)
        with path.open('rb') as f:
            cursor.verify_file(f)
            f.seek(cursor.position)
            if (any(json.loads(f.readline(2**22)) != row for row in seen)
                    or f.tell() != snapshot.position):
                return
        for _ in range(4):
            if not valid():
                return
            time.sleep(.2)
        if valid() and snapshot == Cursor.at_end(path):
            return final['content'], snapshot
    finally:
        rows.close()


class Route(NamedTuple):
    client: str
    chat: Optional[str]  # None = follow active Codex chat, never a wildcard on the wire


class Source(NamedTuple):
    path: Path
    cursor: Cursor


class Pending(NamedTuple):
    route: Route
    epoch: int
    valid: Callable[[], bool]
    probe: Future
    nonce: Optional[str]
    source: Optional[Source] = None
    marked_at: Optional[float] = None


def canonical_uuid(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-fA-F-]{36}', value):
        return
    try:
        normalized = str(UUID(value))
    except ValueError:
        return
    if normalized == value.lower():
        return normalized


def codex_source(chat):
    path = rollout(chat)
    with path.open('rb') as f:
        raw = f.readline(2**21)
        if not raw.endswith(b'\n'):
            raise ValueError('missing chat identity')
        metadata = json.loads(raw)
        if metadata['type'] != 'session_meta' or metadata['payload'].get('id') != chat:
            raise ValueError('unverified chat identity')
        return Source(path, Cursor.mark(f))


def routes(plan):
    groups = plan['groups']
    clients = plan.get('clients', {'codex': {'enabled': True, 'chat': plan.get('chat')}})
    names = [v.strip().casefold() for v in groups.values() if v.strip()]
    result = {}
    for client in ('codex', 'antigravity', 'muse'):
        config = clients.get(client)
        group = groups.get(client, '').strip()
        if (not group or names.count(group.casefold()) != 1 or not isinstance(config, dict)
                or config.get('enabled') is not True):
            continue
        if client == 'codex' and config.get('dotMode') is True:
            continue  # Native Dot is handled exclusively by the dedicated App session.
        if client == 'muse':
            result[group] = Route('muse', None)
        elif client in ('codex', 'antigravity') and config.get('followActive') is True:
            result[group] = Route(client, None)
        elif chat := canonical_uuid(config.get('chat')):
            result[group] = Route(client, chat)
    return result


# Synthesis batches are independent of the duration of a radio transmission.
# Keep the first chunk short (~40-55 chars) on long replies so Volcengine TTS
# returns in ~1.2-1.5s and starts radio playback immediately while the rest
# synthesizes in parallel.
PTT_PIPELINE_CHARS = 115
PTT_FIRST_CHUNK_CHARS = 55
PTT_FIRST_CHUNK_MIN_TOTAL = 75
DOT_TX_LIMIT = 42 * 16000


def _split_long_text(text, max_chars=PTT_PIPELINE_CHARS, first_max_chars=PTT_FIRST_CHUNK_CHARS):
    """Split long text cleanly along sentence boundaries before TTS so no chunk exceeds max_chars."""
    text = text.strip()
    if len(text) <= max_chars and (first_max_chars is None or len(text) <= PTT_FIRST_CHUNK_MIN_TOTAL):
        return [text]
    chunks = []
    rest = text
    strong = '。！？；\n'
    soft = '，、,'
    while True:
        limit = first_max_chars if (not chunks and first_max_chars and len(rest) > PTT_FIRST_CHUNK_MIN_TOTAL) else max_chars
        if len(rest) <= limit:
            break
        window = rest[:limit]
        cut = max((window.rfind(ch) for ch in strong), default=-1)
        if cut < limit // 2:
            cut = max((window.rfind(ch) for ch in soft), default=-1)
        if cut < limit // 3:
            cut = limit - 1
        piece = rest[:cut + 1].strip()
        rest = rest[cut + 1:].strip()
        if piece:
            chunks.append(piece)
    if rest:
        chunks.append(rest)
    return chunks or [text]


def _synth_pcm(text, plan):
    raw = render(text, plan['voice'], plan['rate'])
    if plan.get('soften') is True:
        raw = soften_pauses(raw)
    return prepare_pcm(raw)


def _pack_dot_pcm(parts):
    """Minimize turns, favor full turns over 40s, and avoid a tiny last turn."""
    if len(parts) < 2:
        return parts
    import numpy as np
    pcm = b''.join(parts)
    limit = DOT_TX_LIMIT
    if len(pcm) <= limit:
        return [pcm]
    # Existing synth boundaries are safe even when no internal pause qualifies.
    cuts = {0}
    offset = 0
    for part in parts:
        offset += len(part)
        cuts.add(offset)
    frames = np.frombuffer(pcm, '<i2', count=len(pcm)//160*80).reshape(-1, 80)
    quiet = np.max(np.abs(frames.astype(np.int32)), axis=1) < 160
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    for start, end in edges:
        if start and end < len(quiet) and end-start >= 12:
            cuts.add(int(start+end)*80)
    points = sorted(cuts)
    best = {0: (0, 0, 0, 0, None)}
    for i, end in enumerate(points):
        if not i:
            continue
        choices = []
        for j in range(i-1, -1, -1):
            start = points[j]
            size = end-start
            if size > limit:
                break
            if size >= 1600 and start in best:
                count, short, under, cost, _ = best[start]
                choices.append((count+1, short + (size < 12*16000),
                                under + ((2 if start == 0 else 1)
                                         if end != len(pcm) and size <= 40*16000 else 0),
                                cost+size*size, start))
        if choices:
            best[end] = min(choices)
    end = len(pcm)
    if end not in best:
        return parts
    result = []
    while end:
        start = best[end][-1]
        result.append(pcm[start:end])
        end = start
    return result[::-1]


def _quiet_split(pcm):
    """Keep every sample. Only split at an internal quiet run of at least 120 ms."""
    frames = memoryview(pcm).cast('h')
    count = len(frames) // 160
    mid = count // 2
    for offset in range(count // 6):
        for center in (mid-offset, mid+offset):
            if all(abs(v) < 48 for v in frames[(center-3)*160:(center+3)*160]):
                return [pcm[:center*320], pcm[center*320:]]
    return None


def _bounded_dot_pcm(text, plan, valid):
    """Measure 8 kHz mono PCM before keying. Split text, never cut a spoken sample."""
    if not valid():
        raise RuntimeError('stopped')
    try:
        pcm = _synth_pcm(text, plan)
    except ValueError as exc:
        if str(exc) != 'invalid format or duration' or len(text) < 16:
            raise
        mid = len(text) // 2
        return [part for half in (text[:mid], text[mid:])
                for part in _bounded_dot_pcm(half, plan, valid)]
    if not pcm or len(pcm) % 2:
        raise ValueError('invalid PCM')
    if len(pcm) <= DOT_TX_LIMIT:
        return [pcm]
    pair = _quiet_split(pcm)
    if pair and max(map(len, pair)) <= DOT_TX_LIMIT:
        print('音频超过 42s · 已在句间静音处分段', flush=True)
        return pair
    if len(text) < 2:
        raise ValueError('oversized TTS')
    mid = len(text) // 2
    cuts = [i for i in range(max(1, len(text)//3), min(len(text), 2*len(text)//3+1))
            if text[i-1] in '。！？；，、,\n ']
    cut = min(cuts, key=lambda i: abs(i-mid), default=mid)
    print(f'合成音频 {len(pcm)/16000:.2f}s · 超过 42s，重新分段', flush=True)
    return [part for piece in (text[:cut].strip(), text[cut:].strip()) if piece
            for part in _bounded_dot_pcm(piece, plan, valid)]


def _parallel_batches(batches, plan, valid):
    """Preserve sentence order and cancel queued renders if the turn changes."""
    if len(batches) == 1:
        return _bounded_dot_pcm(batches[0], plan, valid)
    pool = ThreadPoolExecutor(max_workers=min(3, len(batches)), thread_name_prefix='commvm-tts')
    try:
        futures = [pool.submit(_bounded_dot_pcm, text, plan, valid) for text in batches]
        parts = []
        for future in futures:
            if not valid():
                raise RuntimeError('stopped')
            parts.extend(future.result(timeout=75))
        return parts
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


class StreamingChunks(NamedTuple):
    first: list
    rest_future: Future


class Bridge:
    def __init__(self, rt, stop, monitor, plan, fingerprint=None):
        self.rt, self.stop, self.monitor = rt, stop, monitor
        self.plan, self.fingerprint = plan, fingerprint
        self.routes = routes(plan)
        self.group = self.pending = self.ready = self.worker = None
        self.inline_dot = None
        self.inline_slots = []
        self.sender = None
        self.codex_auto_cursors = None
        self.generation = 0
        self.until = 0
        self.lock = threading.Lock()
        # A single microphone must never have overlapping local checks.
        self.probes = ThreadPoolExecutor(max_workers=1, thread_name_prefix='commvm-probe')

    def check_sources(self):
        for group, route in list(self.routes.items()):
            try:
                if route.client == 'codex':
                    if route.chat:
                        codex_source(route.chat)
                elif route.chat:
                    transcript(*route).stat()
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                print(f'{route.client} 回传跳过 · 请检查绑定聊天', flush=True)
                del self.routes[group]
        if not self.routes:
            raise ValueError('no verified chat')

    def check_plan(self):
        if self.fingerprint:
            data = (self.rt/'reply-plan.json').read_bytes()
            if hashlib.sha256(data).hexdigest() != self.fingerprint:
                raise ValueError('binding changed')

    def cancel(self):
        with self.lock:
            self.generation += 1
            if self.pending:
                self.pending.probe.cancel()
            if self.inline_dot:
                self.inline_dot[3].cancel()
            self.inline_slots.clear()
            self.group = self.pending = self.ready = self.inline_dot = self.codex_auto_cursors = None

    def begin(self, group, press):
        self.cancel()
        route = self.routes.get(group)
        if not route or not press or press[0] != group or not press[1] or press[1] == '0':
            return
        token = self.monitor.reply_current(group, press[1])
        if not token:
            return
        try:
            self.check_plan()
            source = None
            if route.client == 'muse':
                source = None
            elif route.client != 'codex':
                if route.chat is None and route.client == 'antigravity':
                    source = Source(None, recent_antigravity_sources())
                else:
                    path = transcript(*route)
                    source = Source(path, Cursor.at_end(path))
            elif route.chat is None:
                self.codex_auto_cursors = recent_codex_sources()
            epoch, sid = self.generation, press[1]
            self.group = group
            started = time.monotonic()
            self.deadline = float('inf')

            def valid():
                return (not self.stop.is_set() and epoch == self.generation
                        and time.monotonic() < self.deadline and self.monitor.reply_current(group, sid) is token)

            def check():
                if not valid():
                    raise RuntimeError('cancelled')
                result = prepare_turn(self.rt, group, valid)
                print(f'回传自检通过 · 按键后 {time.monotonic()-started:.2f} 秒', flush=True)
                return result

            nonce = secrets.token_hex(16) if route.client in ('codex', 'muse') else None
            self.pending = Pending(route, epoch, valid, self.probes.submit(check), nonce, source)
            if nonce:
                print(f'PTT_REPLY_SOURCE:{nonce}', flush=True)
        except Exception:
            print('回传跳过 · 无法定位指定聊天或设置已更改', flush=True)

    def prepare(self, request):
        """Pin an exact chat/file before the App is allowed to arm the Enter."""
        nonce, _, chat = request.partition(':')
        if not re.fullmatch('[0-9a-f]{32}', nonce):
            return
        ticket = self.pending
        ready = False
        if (ticket and ticket.nonce == nonce and ticket.source is None
                and ticket.valid() and canonical_uuid(chat) == chat
                and ticket.route.chat in (None, chat)):
            try:
                self.check_plan()
                source = codex_source(chat)
                if ticket.valid():
                    self.pending = ticket._replace(route=Route('codex', chat),
                                                   source=source, marked_at=time.time())
                    ready = True
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                pass
        status = 'PREPARED' if ready else 'UNAVAILABLE'
        print(f'PTT_REPLY_{status}:{nonce}', flush=True)

    def submitted(self, acknowledgment):
        ticket, self.pending = self.pending, None
        if not ticket:
            return
        route, epoch, valid, probe, nonce, source, marked = ticket
        if (route.client == 'codex' and nonce and acknowledgment == f'codex-dot:{nonce}'
                and valid()):
            self.deadline = time.monotonic() + 180
            self.inline_dot = (nonce, epoch, valid, probe, self.group, set())
            print('回传等待 · 已识别 Codex Dot 窗口，等待回复', flush=True)
            return
        if (route.client == 'muse' and nonce and acknowledgment == f'muse:{nonce}'
                and valid()):
            self.deadline = time.monotonic() + 180
            self.inline_dot = (nonce, epoch, valid, probe, self.group, set())
            print('回传等待 · 已识别 Muse 窗口，等待回复', flush=True)
            return
        parts = acknowledgment.split(':')
        client, fingerprint = parts[0], parts[-1]
        sent_at = None
        codex_auto = False
        if client == 'codex-auto' and route.client == 'codex' and len(parts) == 4 and parts[1] == nonce and re.fullmatch('[0-9]{13}', parts[2]):
            client = 'codex'
            sent_at = int(parts[2]) / 1000
            codex_auto = True
        elif client == 'codex' and len(parts) == 4 and parts[1] == nonce and re.fullmatch('[0-9]{13}', parts[2]):
            sent_at = int(parts[2]) / 1000
        now = time.time()
        verified = (len(parts) == 2 if route.client != 'codex' else
                    (sent_at is not None and now - sent_at < 3) if codex_auto else
                    sent_at is not None and marked is not None
                    and marked - .001 <= sent_at <= now + .001
                    and now - sent_at < 2 and sent_at - marked < 3)
        if ((not source and not codex_auto) or client != route.client or not re.fullmatch('[a-f0-9]{64}', fingerprint)
                or not verified or not valid()):
            probe.cancel()
            self.cancel()
            return
        path, cursor = (None, self.codex_auto_cursors or {}) if codex_auto else source
        print(f'回传等待 · {client} 已锁定本轮聊天', flush=True)
        submitted = time.monotonic()
        submitted_wall = time.time()
        self.deadline = submitted + 180
        confirmation_deadline = submitted + CONFIRM_WINDOW

        def confirmed():
            nonlocal confirmation_deadline
            confirmation_deadline = float('inf')

        def wait():
            try:
                snapshot = None
                matched_path, matched_cursor = path, cursor
                if client == 'codex':
                    if codex_auto:
                        answer = follow_codex_auto(cursor, valid, fingerprint, confirmation_deadline,
                                                   submitted_at=sent_at, accepted=confirmed)
                    else:
                        answer = follow(tail(path, cursor, valid, lambda: confirmation_deadline),
                                        fingerprint, submitted_at=sent_at, accepted=confirmed)
                else:
                    if path is None:
                        match = follow_antigravity_auto(cursor, valid, fingerprint, submitted + 30, submitted_wall)
                        if not match:
                            print('反重力未确认本轮输入或已取消 · 不回传', flush=True)
                            return
                        matched_path, matched_cursor = match
                    answer, snapshot = follow_antigravity(
                        matched_path, matched_cursor, valid, fingerprint) or (None, None)
                if not answer or not valid():
                    print('回传跳过 · 对话未匹配或已取消', flush=True)
                    return
                event = dict(agent=client, turn_id=str(epoch), role='assistant',
                             phase='final_answer', text=answer)
                cap = self.plan['limit']
                text, = replies([json.dumps(event)], max_chars=None)
                if len(text) > cap:
                    window = text[:cap]
                    cut = max((window.rfind(ch) for ch in '。！？；\n'), default=-1)
                    text = (text[:cut + 1] if cut >= max(12, cap // 3) else window).strip()
                if client == 'antigravity':
                    batches = _split_long_text(text)
                    started_tts = time.monotonic()
                    print(f'反重力收到正文 · 提交后 {started_tts-submitted:.2f} 秒', flush=True)
                    parts = _parallel_batches(batches, self.plan, valid)
                    packed = _pack_dot_pcm(parts)
                    pcm = packed[0] if len(packed) == 1 else packed
                    print(f'反重力合成 {len(batches)} 份用时 {time.monotonic()-started_tts:.2f} 秒 · 连播 {len(packed)} 段', flush=True)
                else:
                    pcm = _synth_pcm(text, self.plan)
                rendered = time.monotonic()
                prepared = probe.result(timeout=15)

                def verify_source():
                    self.check_plan()
                    if matched_path is not None:
                        matched_cursor.verify(matched_path)
                        if snapshot and Cursor.at_end(matched_path) != snapshot:
                            raise ValueError('ambiguous reply')

                with self.lock:
                    if valid():
                        verify_source.can_resume = client == 'antigravity' and snapshot is not None
                        self.ready = valid, verify_source, pcm, prepared
                        now = time.monotonic()
                        print(f'回传准备完成 · 提交到合成 {rendered-submitted:.2f} 秒 · 额外等待自检 {now-rendered:.2f} 秒', flush=True)
            except Exception as exc:
                print('回传已跳过 · ' + error_detail(exc), flush=True)

        # Cancelled workers can finish cleanup without suppressing the next group's reply.
        self.worker = threading.Thread(target=wait, daemon=True)
        self.worker.start()

    def inline_dot_reply(self, message, group):
        """Handle a Dot-window reply extracted while running in normal Codex dual-channel mode."""
        if not message or not message.startswith('CODEX_DOT_REPLY:'):
            return
        parts = message.split(':', 2)
        state = self.inline_dot
        if not state or len(parts) != 3:
            return
        nonce, epoch, valid, probe, target_group, sent_texts = state
        if parts[1] != nonce or group != target_group or not valid():
            return
        try:
            if len(parts[2]) > 8192:
                raise ValueError('too long')
            text = base64.b64decode(parts[2], validate=True).decode('utf-8').strip()
            if not text or len(text) > self.plan['limit']:
                return
        except (ValueError, UnicodeError):
            return
        # A turn can have a first answer and up to three follow-ups. Reserve
        # before starting TTS so completion order cannot reorder the answers.
        with self.lock:
            if (state is not self.inline_dot or epoch != self.generation or
                    text in sent_texts or len(sent_texts) >= 4 or not valid()):
                return
            sent_texts.add(text)
            slot = Future()
            self.inline_slots.append(slot)

        def work():
            try:
                self.check_plan()
                if not valid():
                    return
                pieces = _split_long_text(text)
                if len(pieces) > 1:
                    print(f'长回复共 {len(text)} 字 · 并发合成 {len(pieces)} 份，首段就绪即播', flush=True)
                    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='commvm-tts')
                    rest_future = Future()
                    try:
                        f_first = pool.submit(_bounded_dot_pcm, pieces[0], self.plan, valid)
                        f_rest = [pool.submit(_bounded_dot_pcm, p, self.plan, valid) for p in pieces[1:]]
                        first_pcms = f_first.result(timeout=75)
                        if not first_pcms or not valid():
                            return
                        prepared = probe.result(timeout=15)
                        if not valid():
                            return
                        first_chunks = _pack_dot_pcm(first_pcms)
                        print(f'首段合成完成（{len(first_chunks[0])/16000:.1f}s）· 立即开播，后台继续合成其余 {len(f_rest)} 份', flush=True)
                        with self.lock:
                            if epoch == self.generation and valid():
                                slot.set_result((valid, self.check_plan, StreamingChunks(first_chunks, rest_future), prepared))
                        rest_pcms = []
                        for fut in f_rest:
                            if not valid():
                                break
                            rest_pcms.extend(fut.result(timeout=75))
                        rest_chunks = _pack_dot_pcm(rest_pcms) if (rest_pcms and valid()) else []
                        if not rest_future.done():
                            rest_future.set_result(rest_chunks)
                    except Exception as exc:
                        if not rest_future.done():
                            rest_future.set_exception(exc)
                        raise
                    finally:
                        if not rest_future.done():
                            rest_future.set_result([])
                        pool.shutdown(wait=False, cancel_futures=True)
                    return
                else:
                    first_pcm = _bounded_dot_pcm(text, self.plan, valid)
                    if not first_pcm or not valid():
                        return
                    prepared = probe.result(timeout=15)
                    if not valid():
                        return
                    packed = _pack_dot_pcm(first_pcm)
                    payload = packed[0] if len(packed) == 1 else packed
                with self.lock:
                    if epoch == self.generation and valid():
                        slot.set_result((valid, self.check_plan, payload, prepared))
            except Exception as exc:
                print('回传已跳过 · ' + error_detail(exc), flush=True)

            finally:
                if not slot.done():
                    slot.cancel()

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def inline_dot_push(self, message, group):
        """Handle a proactive Dot reminder/push while running in normal Codex dual-channel mode."""
        if not message or not message.startswith('CODEX_DOT_PUSH:'):
            return
        try:
            self.check_plan()
        except Exception:
            return
        clients = self.plan.get('clients') or {}
        codex_cfg = clients.get('codex') if isinstance(clients, dict) else None
        if not isinstance(codex_cfg, dict) or codex_cfg.get('enabled') is not True or codex_cfg.get('dotProactive') is not True:
            return
        codex_group = ((self.plan.get('groups') or {}).get('codex') or '').strip()
        if not codex_group or group != codex_group:
            return
        payload = message[len('CODEX_DOT_PUSH:'):]
        try:
            if len(payload) > 8192:
                raise ValueError('too long')
            text = base64.b64decode(payload, validate=True).decode('utf-8').strip()
            if not text or len(text) > self.plan['limit']:
                return
        except (ValueError, UnicodeError):
            return
        with self.lock:
            self.generation += 1
            epoch = self.generation
            self.inline_slots.clear()
            self.inline_dot = None
            self.group = codex_group
            self.ready = None
        valid = lambda: epoch == self.generation and not self.stop.is_set()

        def work():
            try:
                self.check_plan()
                if not valid():
                    return
                raw = render(text, self.plan['voice'], self.plan['rate'])
                if self.plan.get('soften') is True:
                    raw = soften_pauses(raw)
                pcm = prepare_pcm(raw)
                if not valid():
                    return
                with self.lock:
                    if epoch == self.generation and valid():
                        self.ready = valid, self.check_plan, pcm, None
            except Exception as exc:
                print('回传已跳过 · ' + error_detail(exc), flush=True)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def tx_trace(self, valid):
        # Only manual Dot opts in; the original automatic routes stay unchanged.
        return None

    def busy(self, group):
        if self.group and group != self.group:
            self.cancel()
        if time.monotonic() < self.until:
            return True
        with self.lock:
            ready, self.ready = self.ready, None
            inline = None
            if not ready and self.inline_slots:
                head = self.inline_slots[0]
                if not head.done():
                    return False
                if head.cancelled():
                    self.inline_slots.clear()
                    self.inline_dot = None
                    return False
                inline = self.inline_dot
                ready = self.inline_slots.pop(0).result()
        if not ready:
            return False
        valid, verify_source, pcm, prepared = ready
        if group != self.group or not valid():
            if inline is not None:
                with self.lock:
                    if self.inline_dot is inline:
                        self.inline_slots.clear()
                        self.inline_dot = None
            return False

        def send():
            completed = False
            trace = None
            resources = ExitStack()
            segment = ''
            try:
                trace = self.tx_trace(valid)
                verify_source()
                if valid():
                    is_streaming = isinstance(pcm, StreamingChunks)
                    chunks = list(pcm.first) if is_streaming else (pcm if isinstance(pcm, list) else [pcm])
                    rest_loaded = not is_streaming
                    if is_streaming or any(isinstance(c, (bytes, bytearray)) and len(c) > 22*16000 for c in chunks):
                        # Keep the host awake only for the active reply, including cancellation.
                        awake = resources.enter_context(subprocess.Popen(
                            ['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())],
                            stdin=subprocess.DEVNULL))
                        resources.callback(awake.terminate)
                    connection = None
                    if (is_streaming or len(chunks) > 1) and trace is None:
                        segment = '连播建连 · '
                        connection = resources.enter_context(controller(self.rt))
                    resumed = False
                    idx = 0
                    aborted = False
                    while idx < len(chunks):
                        item = chunks[idx]
                        segment = (
                            f'第 {idx+1} 段（连播） · '
                            if not rest_loaded else f'第 {idx+1}/{len(chunks)} 段 · '
                        )
                        if not valid():
                            print(segment + '来源已失效，停止续播', flush=True)
                            aborted = True
                            break
                        if idx > 0:
                            # Overlap verify_clip with the 0.85s ALSA teardown cooldown so
                            # checking every chunk adds zero extra pause between healthy chunks.
                            since_release = (
                                time.monotonic() - trace.last_release_at
                                if (trace and trace.last_release_at > 0) else 0.0
                            )
                            cooldown_left = max(0.0, 0.85 - since_release)
                            if cooldown_left > 0:
                                time.sleep(cooldown_left)
                            if not valid():
                                print(segment + '冷却期间来源失效，停止续播', flush=True)
                                aborted = True
                                break
                        chunk = item if isinstance(item, (bytes, bytearray)) else item.result(timeout=45)
                        if not chunk or not valid():
                            print(segment + '音频为空或来源失效，停止续播', flush=True)
                            aborted = True
                            break
                        # Keep long multi-chunk playback (e.g. 500-1000 chars) from hitting the initial 120s reply-wait deadline mid-sentence.
                        if hasattr(self, 'deadline'):
                            self.deadline = max(self.deadline, time.monotonic() + len(chunk) / 16000 + 25)
                        if idx:
                            verify_source()
                        if idx == 0:
                            cur_prepared = prepared
                        elif isinstance(prepared, tuple) and len(prepared) == 5:
                            # Reuse the already-verified PTT coordinates for seamless consecutive chunks.
                            cur_prepared = prepared[:4] + (time.monotonic(),)
                        else:
                            cur_prepared = None
                        kwargs = {'prepared': cur_prepared}
                        if getattr(verify_source, 'can_resume', False) is True:
                            trace = TxTrace(lambda: None)
                        if connection is not None:
                            trace = TxTrace(lambda: None)
                            kwargs['connection'] = connection
                        if connection is not None or len(chunk) > 22*16000:
                            print(segment + f'准备发射 {len(chunk)/16000:.2f}s', flush=True)
                        if idx > 0:
                            kwargs['continuation'] = True
                        if trace:
                            kwargs['trace'] = trace
                        try:
                            clip_result = transmit(self.rt, group, chunk, valid, **kwargs)
                        except RuntimeError as exc:
                            if (resumed or exc.args != ('capture I/O failure',)
                                    or getattr(verify_source, 'can_resume', False) is not True
                                    or not trace or not trace.audio_requested or not trace.release_ack
                                    or not 0 < trace.resume_offset < len(chunk) or not valid()):
                                raise
                            resumed = True
                            verify_source()
                            rest = chunk[trace.resume_offset:]
                            print(segment + '已核对断点 · 新连接自检后仅续读尾部', flush=True)
                            wait = 3.0 - (time.monotonic() - trace.last_release_at)
                            if wait > 0:
                                time.sleep(wait)
                            if not valid():
                                aborted = True
                                break
                            ticket = prepare_turn(self.rt, group, valid)
                            verify_source()
                            if not valid():
                                aborted = True
                                break
                            trace = TxTrace(lambda: None)
                            clip_result = transmit(self.rt, group, rest, valid,
                                                   prepared=ticket, trace=trace)
                        if needs_chunk_retry(clip_result):
                            print(segment + '回录断流，停止续播，不重复发射', flush=True)
                            aborted = True
                            break
                        idx += 1
                        if idx == len(chunks) and not rest_loaded:
                            rest_loaded = True
                            if valid():
                                extra = pcm.rest_future.result(timeout=75)
                                if extra:
                                    chunks.extend(extra)
                    if not aborted:
                        completed = True
                elif trace:
                    print('回传中止 · 不重发 · '+trace.failure(RuntimeError('stopped')), flush=True)
            except Exception as exc:
                detail = trace.failure(exc) if trace else type(exc).__name__
                print('回传中止 · 不重发 · '+segment+detail, flush=True)
            finally:
                if inline is not None and not completed:
                    with self.lock:
                        if self.inline_dot is inline:
                            self.inline_slots.clear()
                            self.inline_dot = None
                self.until = time.monotonic()+.8
                resources.close()

        self.until = float('inf')
        # A follow-up may replace worker while the previous audio is sending.
        self.sender = self.worker = threading.Thread(target=send, daemon=True)
        self.sender.start()
        return True

    def close(self):
        self.cancel()
        self.probes.shutdown(wait=False, cancel_futures=True)
        if self.sender and self.sender.is_alive():
            self.sender.join(timeout=6)


def load_bridge(rt, stop, monitor, fingerprint):
    try:
        data = (rt/'reply-plan.json').read_bytes()
        if hashlib.sha256(data).hexdigest() != fingerprint:
            raise ValueError('binding changed')
        p = json.loads(data)
        if (p.get('persistentReplies') is True and p.get('live') is True and p['enabled'] is True
                and routes(p) and p['voice'] in ALL_VOICES
                and 120 <= p['rate'] <= 240 and 20 <= p['limit'] <= 1000):
            return Bridge(rt, stop, monitor, p, fingerprint)
    except Exception:
        pass
    print('回传未启用 · 请检查聊天和群绑定', flush=True)

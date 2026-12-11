"""Send locally transcribed BlackHole PTT commands to one bound Codex chat."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import fcntl
import os
from pathlib import Path
import re
import select
import selectors
import signal
import subprocess
import sys
from threading import Event
import time

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
import numpy as np
from opencc import OpenCC

from ptt_command_buffer import CommandBuffer, VoiceShortcuts, clean_phrase, trim_terminal_punctuation

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / ".ptt-runtime"
TARGET = os.environ.get("PTT_CODEX_THREAD", "")
CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")
FRAME_SAMPLES = 960
FRAME_BYTES = FRAME_SAMPLES * 8
FRAMES_PER_SECOND = 50
PTT_CHIME_DEBOUNCE_SECONDS = 0.30
PTT_RELEASE_GUARD_FRAMES = 12
LONG_CAPTURE_SECONDS = 60
DOUBAO_SEGMENT_SECONDS = 12


class SpeechFrames:
    def __init__(self, threshold, silence_ms, minimum_voice_ms, stereo_output=False, long_capture=False):
        self.threshold = threshold
        self.stereo_output = stereo_output
        self.long_capture = long_capture
        self.silence_frames = (silence_ms + 19) // 20
        self.minimum_voice_frames = (minimum_voice_ms + 19) // 20
        self.leading = deque(maxlen=10)
        self.frames = []
        self.reset()

    def reset(self):
        self.frames.clear()
        self.leading.clear()
        self.trailing = self.voice = self.recorded_frames = 0

    def push(self, stereo, quick_followup=False):
        mono = stereo.reshape(-1, 2).mean(axis=1, dtype=np.float32)
        active = np.sqrt(np.mean(mono ** 2)) > self.threshold
        samples = stereo if self.stereo_output else mono
        if not self.frames:
            self.leading.append(samples)
            if active:
                self.frames = list(self.leading)
                self.voice = self.recorded_frames = 1
                if self.long_capture:
                    message = ("开始收音 · 简短结束词将立即识别" if quick_followup
                               else "长段录音开始 · 正在连续录制 60 秒")
                    print(message, flush=True)
            return None
        self.frames.append(samples)
        self.recorded_frames += 1
        self.voice += int(active)
        self.trailing = 0 if active else self.trailing + 1
        if self.long_capture:
            if self.recorded_frames % (FRAMES_PER_SECOND * 15) == 0:
                seconds = self.recorded_frames // FRAMES_PER_SECOND
                print(f"长段录音 · 已录制 {seconds}/{LONG_CAPTURE_SECONDS} 秒", flush=True)
            quick = (quick_followup and self.trailing >= self.silence_frames
                     and self.recorded_frames - self.trailing <= 2 * FRAMES_PER_SECOND)
            if not quick and self.recorded_frames < FRAMES_PER_SECOND * LONG_CAPTURE_SECONDS:
                return None
            end = len(self.frames) - max(0, self.trailing - 10) if quick else len(self.frames)
        else:
            limit = FRAMES_PER_SECOND * (DOUBAO_SEGMENT_SECONDS if self.stereo_output else 30)
            if self.trailing < self.silence_frames and len(self.frames) < limit:
                return None
            end = len(self.frames) - max(0, self.trailing - 10)
        result = None
        if self.voice >= self.minimum_voice_frames:
            audio = np.concatenate(self.frames[:end])
            result = audio if self.stereo_output else audio[::3].copy()
        self.reset()
        return result


def replay_segments(audio, threshold):
    """Split only after capture, preferring a quiet cut and keeping samples in order."""
    frames = audio.reshape(-1, FRAME_SAMPLES, 2)
    mono = frames.mean(axis=2, dtype=np.float32)
    levels = np.sqrt(np.mean(mono ** 2, axis=1))
    active = np.flatnonzero(levels > threshold)
    if not active.size:
        return []
    last = min(len(frames), active[-1] + 11)
    limit = FRAMES_PER_SECOND * DOUBAO_SEGMENT_SECONDS
    min_tail = FRAMES_PER_SECOND * 2
    segments = []
    start = 0
    while last - start > limit:
        end = min(start + limit, last - min_tail)
        quiet_start = end - FRAMES_PER_SECOND * 2
        quiet = np.flatnonzero((levels[quiet_start - 1:end - 1] <= threshold)
                               & (levels[quiet_start:end] <= threshold))
        if quiet.size:
            end = quiet_start + quiet[-1]
        if np.any(levels[start:end] > threshold):
            segments.append(frames[start:end].reshape(-1))
        start = end
    if np.any(levels[start:last] > threshold):
        segments.append(frames[start:last].reshape(-1))
    return segments


def _orthonormal_tone_basis(samples, frequencies):
    t = np.arange(samples, dtype=np.float64) / 48_000
    columns = [fn(2 * np.pi * hz * t) for hz in frequencies for fn in (np.sin, np.cos)]
    basis, _ = np.linalg.qr(np.column_stack(columns))
    return basis.astype(np.float32)


class PTTChime:
    """Detect ~879 Hz press/release chimes with 5 ms-stepped 40/60 ms sliding FFT band checks."""

    max_frames = 5
    step_samples = FRAME_SAMPLES // 4  # 5 ms step (240 samples)
    press_windows = (FRAME_SAMPLES * 3, FRAME_SAMPLES * 2)  # 60 ms and 40 ms
    release_window = FRAME_SAMPLES * 3  # 60 ms
    _windows = {
        size: np.hanning(size).astype(np.float32)
        for size in (FRAME_SAMPLES * 2, FRAME_SAMPLES * 3)
    }
    _q1_band = _orthonormal_tone_basis(FRAME_SAMPLES, (844.0, 868.0, 879.0, 890.0, 914.0))

    def __init__(self):
        self.buffer = np.zeros(0, dtype=np.float32)
        self.diag_history = deque(maxlen=75)

    def reset(self):
        self.buffer = np.zeros(0, dtype=np.float32)
        self.diag_history.clear()

    def pop_diagnostic(self):
        if not self.diag_history:
            return None
        candidates = [item for item in self.diag_history if item is not None]
        self.diag_history.clear()
        return max(candidates, key=lambda item: item[2]) if candidates else None

    @staticmethod
    def _subspace_share(samples, basis):
        energy = float(np.dot(samples, samples))
        if energy <= 0:
            return 0.0
        projection = samples @ basis
        return float(np.dot(projection, projection)) / energy

    @classmethod
    def is_tone_frame(cls, mono, level):
        return level >= 0.001 and cls._subspace_share(mono, cls._q1_band) >= 0.70

    def observe(self, mono, level, *, check_press=False, check_release=False):
        keep = FRAME_SAMPLES * (self.max_frames - 1)
        self.buffer = np.concatenate((self.buffer[-keep:], mono)) if self.buffer.size else mono.copy()
        if not (check_press or check_release):
            return None, 0

        if check_press:
            best_frame_diag = None
            for win_samples in self.press_windows:
                if self.buffer.size < win_samples:
                    continue
                base_frames = win_samples // FRAME_SAMPLES
                for step_index in range(4):
                    offset = step_index * self.step_samples
                    end = self.buffer.size - offset
                    if end < win_samples:
                        break
                    matched, diag = self._check_press_window(self.buffer[end - win_samples:end])
                    if diag is not None and (best_frame_diag is None or diag[2] > best_frame_diag[2]):
                        best_frame_diag = diag
                    if matched:
                        self.reset()
                        return "press", base_frames + int(offset > 0)
            self.diag_history.append(best_frame_diag)

        if check_release and self.buffer.size >= self.release_window:
            base_frames = self.release_window // FRAME_SAMPLES
            for step_index in range(4):
                offset = step_index * self.step_samples
                end = self.buffer.size - offset
                if end < self.release_window:
                    break
                if self._is_release_window(self.buffer[end - self.release_window:end]):
                    self.reset()
                    return "release", base_frames + int(offset > 0)

        return None, 0

    @classmethod
    def _check_press_window(cls, samples):
        n = samples.size
        rms = float(np.sqrt(float(np.dot(samples, samples)) / n))
        if rms < 0.0008:
            return False, None
        half = n // 2
        if (np.sqrt(float(np.dot(samples[:half], samples[:half])) / half) < 0.0006
                or np.sqrt(float(np.dot(samples[half:], samples[half:])) / (n - half)) < 0.0006):
            return False, None
        power = np.abs(np.fft.rfft(samples * cls._windows[n], n=4096)) ** 2
        total = float(np.sum(power))
        if not np.isfinite(total) or total <= 0:
            return False, None
        center = int(np.argmax(power))
        strength = float(power[center])
        if strength <= 0:
            return False, None
        lo = max(0, center - 6)
        hi = min(len(power), center + 7)
        band_share = float(np.sum(power[lo:hi])) / total
        oob = max(float(np.max(power[:max(1, lo - 1)])), float(np.max(power[min(len(power) - 1, hi + 1):])))
        oob_ratio = oob / strength
        peak_hz = int(round(center * 48_000 / 4096))
        diag = (peak_hz, rms, band_share, oob_ratio) if 68 <= center <= 82 else None
        matched = 73 <= center <= 77 and band_share >= 0.80 and oob_ratio < 0.060
        return matched, diag

    @classmethod
    def _is_release_window(cls, samples):
        n = samples.size
        if np.sqrt(float(np.dot(samples, samples)) / n) < 0.001:
            return False
        for index in range(n // FRAME_SAMPLES):
            segment = samples[index * FRAME_SAMPLES:(index + 1) * FRAME_SAMPLES]
            seg_rms = np.sqrt(float(np.dot(segment, segment)) / FRAME_SAMPLES)
            if seg_rms < 0.0007 or cls._subspace_share(segment, cls._q1_band) < 0.75:
                return False
        power = np.abs(np.fft.rfft(samples * cls._windows[n], n=4096)) ** 2
        center = int(np.argmax(power))
        if not 74 <= center <= 76:
            return False
        strength = float(power[center])
        if not np.isfinite(strength) or strength <= 0:
            return False
        if max(float(np.max(power[:68])), float(np.max(power[83:]))) >= 0.038 * strength:
            return False
        ratios = (power[center - 3] / strength, power[center + 3] / strength)
        return max(ratios) <= 0.018


def monitor_hands_free(source, threshold, on_signal, end_requested,
                       recording, idle_seconds=3, clock=time.monotonic, pending=None,
                       queued_idle_seconds=None, minimum_voice_ms=160, forward_audio=None,
                       last_release_at=None):
    """Wait for audio before arming the IME, then count one minute without replay."""
    latest = None
    voice_frames = (minimum_voice_ms * FRAMES_PER_SECOND + 999) // 1000
    idle_frames = idle_seconds * FRAMES_PER_SECOND
    queued_idle_frames = idle_frames
    if queued_idle_seconds is not None:
        queued_idle_frames = min(idle_frames, queued_idle_seconds * FRAMES_PER_SECOND)
    if pending is None:
        pending = bytearray()
    queued_bytes = len(pending)
    queued_round = False
    rejected = False
    captured = 0
    active_frames = 0
    quiet_frames = 0
    after_press_voice_frames = max(voice_frames, 6)
    pre_roll = 14 if forward_audio is not None else 7
    leading = deque(maxlen=after_press_voice_frames + pre_roll)
    chime = PTTChime() if forward_audio is not None else None
    waiting_for_speech = False
    trailing = deque()

    def finish(reason):
        if trailing:
            forward_audio(b"".join(trailing))
        return reason

    with selectors.DefaultSelector() as reads:
        reads.register(source, selectors.EVENT_READ)
        while latest is None or clock() < latest:
            if captured and not queued_round and not rejected and end_requested():
                return finish("ending")
            if len(pending) < FRAME_BYTES:
                if not reads.select(timeout=0.25):
                    continue
                chunk = os.read(source.fileno(), 65536)
                if not chunk:
                    raise RuntimeError("BlackHole capture stopped")
                pending.extend(chunk)
            while len(pending) >= FRAME_BYTES:
                from_queue = queued_bytes >= FRAME_BYTES
                queued_bytes = max(0, queued_bytes - FRAME_BYTES)
                raw = bytes(pending[:FRAME_BYTES])
                frame = np.frombuffer(raw, dtype="<f4")
                del pending[:FRAME_BYTES]
                mono = frame.reshape(-1, 2).mean(axis=1, dtype=np.float32)
                level = float(np.sqrt(np.mean(mono ** 2))) if np.isfinite(mono).all() else 0
                audible = level > threshold
                in_debounce = (last_release_at is not None
                               and (clock() - last_release_at) < PTT_CHIME_DEBOUNCE_SECONDS)
                can_check_press = captured == 0 and not from_queue and not in_debounce
                can_check_release = captured > PTT_RELEASE_GUARD_FRAMES and not queued_round and not rejected
                tone, tone_frames = (
                    chime.observe(mono, level, check_press=can_check_press, check_release=can_check_release)
                    if chime is not None else (None, 0)
                )
                if can_check_release and tone == "release":
                    prior_chime_frames = min(len(trailing), max(0, tone_frames - 1))
                    if not waiting_for_speech and prior_chime_frames:
                        for _ in range(prior_chime_frames):
                            trailing.pop()
                        del recording[-prior_chime_frames * FRAME_BYTES:]
                    return finish("released")
                if captured == 0:
                    leading.append(raw)
                    if active_frames == 0:
                        queued_round = from_queue
                    active_frames = active_frames + 1 if audible else 0
                    if tone == "press":
                        leading.clear()
                        active_frames = 0
                        if queued_round:
                            continue
                        waiting_for_speech = True
                        print("识别到 PTT 按下滴声 · 提前唤起豆包", flush=True)
                    elif active_frames < voice_frames:
                        continue
                    else:
                        if not queued_round and chime is not None:
                            diag = chime.pop_diagnostic()
                            if diag is not None:
                                hz, rms, share, oob = diag
                                print(f"未检出按下滴声（前导候选 {hz} Hz, RMS={rms:.4f}, 频带占比={share:.2f}, 带外比={oob:.3f}）",
                                      flush=True)
                            else:
                                print("未检出按下滴声（前导无 ~879 Hz 窄带信号）", flush=True)
                    latest = clock() + LONG_CAPTURE_SECONDS + 5
                    if queued_round:
                        print("检测到收尾期间的对讲语音 · 已排队", flush=True)
                    else:
                        reply = on_signal(pending)
                        if reply not in ("OK", "SKIP"):
                            raise RuntimeError("未收到 App 的豆包启动确认 · 请重新启动监听")
                        rejected = reply == "SKIP"
                        if rejected:
                            # Consume this utterance without re-arming on each audible frame.
                            latest = None
                            print("本段未启动豆包听写 · 等待静音后恢复待命", flush=True)
                        else:
                            path = "从专用通道送入豆包" if forward_audio else "豆包直接收听 BlackHole"
                            print(f"听写已开始 · {path}", flush=True)
                    captured = max(0, active_frames - 1)
                    if not rejected and not waiting_for_speech:
                        initial = b"".join(leading)
                        recording.extend(initial)
                        if forward_audio and not queued_round:
                            forward_audio(initial)
                elif waiting_for_speech and not rejected:
                    if active_frames == 0 and captured <= 6 and chime is not None and chime.is_tone_frame(mono, level):
                        quiet_frames = 0
                        captured += 1
                        continue
                    leading.append(raw)
                    active_frames = active_frames + 1 if audible else 0
                    if active_frames >= after_press_voice_frames:
                        waiting_for_speech = False
                        initial = b"".join(leading)
                        recording.extend(initial)
                        forward_audio(initial)
                elif not rejected:
                    recording.extend(raw)
                    if forward_audio and not queued_round:
                        # Hold up to a chime length so the release sound need not reach Doubao.
                        trailing.append(raw)
                        if len(trailing) > PTTChime.max_frames:
                            forward_audio(trailing.popleft())
                quiet_frames = 0 if audible else quiet_frames + 1
                captured += 1
                if rejected:
                    if quiet_frames >= idle_frames:
                        return "skipped"
                    continue
                if not queued_round and captured % (15 * FRAMES_PER_SECOND) == 0:
                    print(f"免按听写 · {captured // FRAMES_PER_SECOND}/60 秒", flush=True)
                if quiet_frames >= (queued_idle_frames if queued_round else idle_frames):
                    return finish("queued" if queued_round else "idle")
                if captured == LONG_CAPTURE_SECONDS * FRAMES_PER_SECOND:
                    return finish("queued" if queued_round else "limit")
    return finish("queued" if queued_round and captured else "timeout")


@contextmanager
def buffer_capture(source, pending):
    """Keep receiving BlackHole 2ch while a different device is playing."""
    finished = Event()

    def collect():
        while not finished.is_set():
            if select.select([source], [], [], 0.1)[0]:
                data = os.read(source.fileno(), 65536)
                if not data:
                    raise RuntimeError("BlackHole capture stopped")
                pending.extend(data)

    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(collect)
        try:
            yield
        finally:
            finished.set()
            future.result()


def run_hands_free(args, doubao):
    isolated = args.isolated_audio
    capture = ([doubao.play.with_name("capture_ptt_input"), "--isolated-stream"] if isolated
               else [RUNTIME / "capture_blackhole", "--stream"])
    child = subprocess.Popen(capture, stdout=subprocess.PIPE)
    armed = False
    pending = bytearray()
    feed = None
    last_release_at = None

    def on_signal(buffered_audio):
        nonlocal armed, feed
        print("检测到对讲语音 · 正在触发豆包免按", flush=True)
        print("PTT_HANDSFREE_BEGIN", flush=True)
        reply = doubao.wait_for_app_message(args.stopping, 8, drain_audio=child.stdout,
                                            buffered_audio=buffered_audio)
        armed = reply == "OK"
        if armed and isolated:
            feed = doubao.live_feed()
            # Give the activated input method a short silent lead before the cached speech.
            feed.send(bytes(12 * FRAME_BYTES))
        return reply

    def forward_audio(chunk):
        if feed is not None:
            feed.send(chunk)

    def end_requested():
        return bool(select.select([sys.stdin], [], [], 0)[0]) and doubao.read_control_message() == "END"

    def end_round():
        nonlocal armed
        if armed:
            print("PTT_DIRECT_END", flush=True)
            armed = False

    def stop_capture():
        try:
            if child.poll() is None:
                child.terminate()
            child.stdout.close()
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()

    try:
        while not args.stopping.is_set():
            print("免按已待命 · 等待 BlackHole 收到对讲语音", flush=True)
            recording = bytearray()
            result = monitor_hands_free(
                child.stdout, args.threshold, on_signal, end_requested, recording,
                idle_seconds=args.hands_free_idle_seconds, pending=pending,
                queued_idle_seconds=args.silence_ms / 1000, minimum_voice_ms=args.minimum_voice_ms,
                forward_audio=forward_audio if isolated else None,
                last_release_at=last_release_at,
            )
            last_release_at = time.monotonic() if result == "released" else None
            if result == "skipped":
                # The bytes left after the quiet boundary belong to the next listening round.
                continue
            if result == "queued":
                print("排队语音已录完 · 正在准备豆包 Fn 回放", flush=True)
            elif result == "ending":
                print("免按听写 · 检测到结束词，正在退出听写", flush=True)
            elif result == "released":
                print("识别到 PTT 松开滴声 · 正在结束豆包免按", flush=True)
            elif result == "idle":
                print(f"免按听写 · 连续静音 {args.hands_free_idle_seconds} 秒，正在退出听写", flush=True)
            elif result == "limit":
                print("免按听写 · 60 秒已到，正在结束并检查结束词", flush=True)
            elif armed:
                print("免按听写已结束 · 未收到完整音频", flush=True)
            reply = None
            if feed is not None:
                closing_feed, feed = feed, None
                with buffer_capture(child.stdout, pending):
                    closing_feed.close()
            if armed:
                end_round()
                reply = doubao.wait_for_app_message(args.stopping, 30, ignore_end=True,
                                                    drain_audio=child.stdout, buffered_audio=pending)
                if not reply and not args.stopping.is_set():
                    raise RuntimeError("等待豆包收尾确认超时 · 请重新启动监听")
            if (result == "queued" or reply == "NO_TEXT") and not args.stopping.is_set():
                clips = replay_segments(np.frombuffer(recording, dtype="<f4"), args.threshold)
                if clips:
                    if not isolated:
                        # The legacy mode shares the device with the player.
                        stop_capture()
                    background = buffer_capture(child.stdout, pending) if isolated else nullcontext()
                    with background:
                        if reply == "NO_TEXT":
                            print("免按未写入文字 · 用本轮音频补听一次", flush=True)
                        complete = True
                        for index, clip in enumerate(clips, 1):
                            if args.stopping.is_set():
                                break
                            success = doubao.dictate_in_target(
                                clip, Event(), args.stopping, complete and index == len(clips),
                                check_unchanged=reply == "NO_TEXT" and index == 1,
                                queued=result == "queued",
                            )
                            complete = complete and success
                            if index == 1 and not success:
                                break
                        if not complete and not args.stopping.is_set():
                            mode = "排队回放" if result == "queued" else "补听"
                            print(f"{mode}未完整成功 · 已保留草稿", flush=True)
                    if args.stopping.is_set():
                        return
                    if not isolated:
                        del pending[len(pending) // FRAME_BYTES * FRAME_BYTES:]
                        child = subprocess.Popen(capture, stdout=subprocess.PIPE)

    finally:
        try:
            if feed is not None:
                feed.close(abort=True)
        finally:
            end_round()
            stop_capture()


def run(args):
    if getattr(args, "telemic", False):
        from ptt_telemic import run_telemic

        run_telemic(args.stopping)
        return
    if not args.live_typing:
        print(f"Target Codex chat: {args.thread}", flush=True)
    if args.send:
        subprocess.run([CODEX, "app-server", "daemon", "version"], check=True,
                       capture_output=True, timeout=8)
    simplify = OpenCC("t2s")
    commands = CommandBuffer(args.end_phrase)
    last_speech = 0.0
    submitted = False

    def handle_text(text, observed, allow_ending=True):
        nonlocal last_speech, submitted
        if args.stopping.is_set() or (args.expect and submitted):
            return
        if not text:
            return
        merge_seconds = max(args.merge_seconds, 180) if args.long_capture else args.merge_seconds
        if observed - last_speech > merge_seconds:
            args.shortcuts.last_edit = None
            if commands.pending:
                commands.pending.clear()
                print(f"草稿已超过 {merge_seconds} 秒未续接，已清空。", flush=True)
        last_speech = observed
        print(f"Transcript: {text}", flush=True)
        if not allow_ending:
            args.shortcuts.last_edit = None
            commands.pending.append(text)
            return
        action = args.shortcuts.apply(commands, text)
        if action is not None:
            preview = "\n".join(commands.pending) or "（空）"
            print(f"快捷指令：{action}\n待发送文字：{preview}", flush=True)
            return
        args.shortcuts.last_edit = None
        command = commands.accept(text)
        if not command:
            if trim_terminal_punctuation(text.strip()) == commands.end_phrase:
                print("已识别结束词，但没有可提交的草稿。", flush=True)
            elif args.send:
                print(f"已加入草稿 · 等待「{args.end_phrase}」提交", flush=True)
            return
        if not args.send:
            print(f"DRY RUN, would send to bound Codex chat: {command}", flush=True)
            return
        if args.expect:
            canonical = lambda value: re.sub(r"[\W_]+", "", value)
            if canonical(command) != canonical(args.expect):
                print("Ignored: speech did not match the one-shot test phrase", flush=True)
                return
            submitted = True
        if args.stopping.is_set():
            return
        print("已识别结束词 · 正在提交到 Codex", flush=True)
        result = subprocess.run([CODEX, "queue", "--thread", args.thread, "--message", command,
                                 "--resume"], cwd=ROOT, capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise RuntimeError(f"Codex submit failed; no automatic retry: {result.stderr.strip()}")
        if "message was queued" in result.stderr.lower() and "could not resume" in result.stderr.lower():
            print("Codex queued the message; the active chat may consume it. Not resending.",
                  flush=True)
        else:
            print(f"Accepted by Codex; {time.monotonic()-observed:.2f}s after segment detection",
                  flush=True)
        if result.stderr.strip():
            print(result.stderr.strip(), flush=True)

    if args.transcript_stdin:
        print("READY", flush=True)
        for line in sys.stdin:
            handle_text(simplify.convert(line.strip()), time.monotonic())
        return

    replaying = Event()
    after_long_batch = Event()
    if args.doubao_auto:
        from ptt_doubao import DictationFocusError, DoubaoTranscriber

        doubao = DoubaoTranscriber(RUNTIME, isolated=args.isolated_audio)
        if args.hands_free:
            run_hands_free(args, doubao)
            return

        def process_segment(audio, observed, allow_ending):
            if args.stopping.is_set():
                return False
            if args.live_typing:
                return doubao.dictate_in_target(audio, replaying, args.stopping, allow_ending)
            try:
                text = doubao.transcribe(audio, replaying, args.stopping)
            except DictationFocusError as error:
                print(f"豆包未返回文字 · {error} 监听仍在运行。", flush=True)
                return False
            if text:
                handle_text(simplify.convert(text), observed, allow_ending)
                return True
            if not args.stopping.is_set():
                print("豆包未返回文字 · 已重试一次，草稿未发送，请重说这一段", flush=True)
            return False

        def process(audio, observed):
            if not args.long_capture or len(audio) < FRAMES_PER_SECOND * LONG_CAPTURE_SECONDS * FRAME_SAMPLES * 2:
                process_segment(audio, observed, True)
                return
            clips = replay_segments(audio, args.threshold)
            print(f"60 秒录音完成 · 开始按顺序转写 {len(clips)} 段", flush=True)
            complete = True
            for index, clip in enumerate(clips, 1):
                if args.stopping.is_set():
                    return
                print(f"长段转写 · {index}/{len(clips)}", flush=True)
                result = process_segment(clip, observed, complete and index == len(clips))
                complete = complete and result
            if not args.stopping.is_set():
                after_long_batch.set()
                if not complete:
                    print("长段录音有片段未转写成功 · 已取消自动发送，请检查草稿", flush=True)
                print(f"长段转写结束 · 可单独说「{args.end_phrase}」快速发送草稿", flush=True)
    else:
        from faster_whisper import WhisperModel

        model = WhisperModel(str(RUNTIME / "model-small"), device="cpu", compute_type="int8",
                             cpu_threads=4, local_files_only=True)

        def process(audio, observed):
            segments, _ = model.transcribe(
                audio, language="zh", beam_size=args.beam_size, vad_filter=False,
                condition_on_previous_text=False, no_speech_threshold=0.6,
                initial_prompt=f"普通话语音，请使用简体中文。结束指令说：{args.end_phrase}。")
            text = simplify.convert("".join(s.text for s in segments).strip())
            handle_text(text, observed)

    started = time.monotonic()
    frames = SpeechFrames(args.threshold, args.silence_ms, args.minimum_voice_ms,
                          stereo_output=args.doubao_auto, long_capture=args.long_capture)
    child = subprocess.Popen([RUNTIME / "capture_blackhole", "--stream"], stdout=subprocess.PIPE)
    pending = bytearray()
    jobs = deque()
    try:
        with selectors.DefaultSelector() as reads, ThreadPoolExecutor(max_workers=1) as worker:
            reads.register(child.stdout, selectors.EVENT_READ)
            while not submitted and (not args.seconds or time.monotonic() - started < args.seconds
                                     or (args.long_capture and frames.recorded_frames)):
                while jobs and jobs[0].done():
                    jobs.popleft().result()
                if not reads.select(timeout=0.25):
                    if child.poll() is not None:
                        raise RuntimeError("BlackHole capture process exited")
                    continue
                chunk = os.read(child.stdout.fileno(), 65536)
                if not chunk:
                    raise RuntimeError("BlackHole capture stopped")
                if replaying.is_set():
                    # Discard the shared audio only while the player writes back to BlackHole.
                    pending.clear()
                    frames.reset()
                    continue
                pending.extend(chunk)
                while len(pending) >= FRAME_BYTES:
                    frame = np.frombuffer(bytes(pending[:FRAME_BYTES]), dtype="<f4")
                    del pending[:FRAME_BYTES]
                    if not np.isfinite(frame).all():
                        raise RuntimeError("Invalid BlackHole PCM")
                    utterance = frames.push(frame, quick_followup=after_long_batch.is_set())
                    if utterance is not None:
                        if len(jobs) >= 8:
                            raise RuntimeError("Transcription cannot keep up with input")
                        jobs.append(worker.submit(process, utterance, time.monotonic()))
                        if args.long_capture and args.seconds and time.monotonic() - started >= args.seconds:
                            break

            for job in jobs:
                job.result()
    finally:
        if child.poll() is None:
            child.terminate()
        child.stdout.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--thread", default=TARGET, help="Override the bound Codex chat for this run")
    parser.add_argument("--end-phrase", default="完毕")
    parser.add_argument("--seconds", type=int, default=0, help="Stop after this many seconds")
    parser.add_argument("--send", action="store_true", help="Enable submission to the bound Codex chat")
    parser.add_argument("--expect", help="Enable a one-shot test that sends only this exact prompt")
    parser.add_argument("--transcript-stdin", action="store_true",
                        help="Dry-run on manually entered transcripts, one segment per line")
    parser.add_argument("--doubao-auto", action="store_true",
                        help="Use automatic Doubao Fn activation and BlackHole replay")
    parser.add_argument("--live-typing", action="store_true",
                        help="Replay audio for native Doubao dictation in the selected editor")
    parser.add_argument("--hands-free", action="store_true",
                        help="Use live BlackHole audio in the native Doubao hands-free editor")
    parser.add_argument("--telemic", action="store_true",
                        help="Read Xiaomi Intercom cache and feed the input-only Telemic device")
    parser.add_argument("--isolated-audio", action="store_true",
                        help="Capture BlackHole 2ch and send live and replay audio to BlackHole 16ch")
    parser.add_argument("--hands-free-idle-seconds", type=int, default=3,
                        help="End hands-free dictation after this many seconds of silence")
    parser.add_argument("--long-capture", action="store_true",
                        help="Capture 60 seconds before starting any Doubao replay")
    parser.add_argument("--threshold", type=float, default=0.003)
    parser.add_argument("--silence-ms", type=int, default=840)
    parser.add_argument("--minimum-voice-ms", type=int, default=160)
    parser.add_argument("--merge-seconds", type=int, default=45)
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--delete-phrase", default="")
    parser.add_argument("--remove-last-phrase", default="")
    parser.add_argument("--clear-phrase", default="")
    parser.add_argument("--undo-phrase", default="")
    args = parser.parse_args()
    if (args.send or args.thread) and not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", args.thread):
        parser.error("--thread requires a Codex chat UUID")
    if not 1 <= args.hands_free_idle_seconds <= 15:
        parser.error("--hands-free-idle-seconds must be between 1 and 15")
    if args.telemic and (not args.hands_free or args.isolated_audio):
        parser.error("--telemic requires hands-free live typing without BlackHole isolated mode")
    if args.isolated_audio and not args.hands_free:
        parser.error("--isolated-audio requires --hands-free")
    if args.hands_free and (not args.live_typing or args.long_capture):
        parser.error("--hands-free requires live typing and replaces recording/replay")
    if args.long_capture and not args.doubao_auto:
        parser.error("--long-capture requires automatic Doubao")
    if args.live_typing and (args.send or args.transcript_stdin or not args.doubao_auto):
        parser.error("--live-typing requires automatic Doubao and cannot use direct message submission")
    if args.expect and not args.send:
        parser.error("--expect requires --send")
    if args.seconds < 0 or not re.fullmatch(r"[\u3400-\u9fff]{2,12}", args.end_phrase):
        parser.error("Use a Chinese ending phrase of 2–12 characters and a nonnegative time limit")
    if not (0.0005 <= args.threshold <= 0.020 and 200 <= args.silence_ms <= (4000 if args.doubao_auto else 2500)
            and 60 <= args.minimum_voice_ms <= 500 and 5 <= args.merge_seconds <= 180
            and 1 <= args.beam_size <= 10):
        parser.error("Transcription parameters out of range")
    phrases = [clean_phrase(phrase) for phrase in (args.end_phrase, args.remove_last_phrase, args.clear_phrase, args.undo_phrase)]
    configured = [phrase for phrase in phrases if phrase]
    if len(set(configured)) != len(configured):
        parser.error("结束词和快捷指令须各不相同")
    try:
        args.shortcuts = VoiceShortcuts(args.delete_phrase, args.remove_last_phrase, args.clear_phrase, args.undo_phrase)
    except ValueError as error:
        parser.error(str(error))
    if args.doubao_auto and args.transcript_stdin:
        parser.error("--doubao-auto requires audio input")
    args.stopping = Event()
    if args.transcript_stdin:
        if args.send or args.seconds:
            parser.error("--transcript-stdin is a dry run that ends when stdin closes")
        run(args)
        return
    def stop(*_):
        args.stopping.set()
        if not args.telemic:
            raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with (RUNTIME / "codex-voice.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            run(args)
        except KeyboardInterrupt:
            pass
        except BrokenPipeError:
            if not args.telemic:
                raise


if __name__ == "__main__":
    main()

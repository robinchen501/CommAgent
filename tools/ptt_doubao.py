"""Replay short PTT segments into an explicitly selected Doubao input source."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import os
from pathlib import Path
from queue import Queue
import subprocess
import select
import sys
import tempfile
import time


class AudioProperty(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("selector", "scope", "element")]


def verify_audio_routes():
    audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    devices = []
    for selector in (b"dIn ", b"dOut", b"sOut"):
        address = AudioProperty(int.from_bytes(selector, "big"), int.from_bytes(b"glob", "big"), 0)
        device = ctypes.c_uint32()
        size = ctypes.c_uint32(ctypes.sizeof(device))
        status = audio.AudioObjectGetPropertyData(1, ctypes.byref(address), 0, None,
                                                   ctypes.byref(size), ctypes.byref(device))
        if status or not device.value:
            raise RuntimeError("无法读取系统音频路由")
        devices.append(device.value)
    # The capture executable separately checks that both outputs are BlackHole.
    if len(set(devices)) != 1:
        raise RuntimeError("豆包自动听写要求输入、输出和提示音均使用 BlackHole 2ch")


class DictationFocusError(RuntimeError):
    """The PTT dictation surface is temporarily unavailable."""


class LiveAudioFeed:
    """Write audio on a worker so the BlackHole reader never waits for the player."""

    def __init__(self, executable):
        self.process = subprocess.Popen([executable], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        self.frames = Queue()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.finished = self.worker.submit(self.write_audio)

    def write_audio(self):
        with self.process.stdin as stream:
            while True:
                chunk = self.frames.get()
                if chunk is None:
                    break
                stream.write(chunk)
                stream.flush()

    def send(self, chunk):
        if self.finished.done():
            self.finished.result()
        self.frames.put_nowait(chunk)

    def close(self, *, abort=False):
        self.frames.put_nowait(None)
        try:
            if abort:
                self.process.terminate()
            self.process.wait(timeout=12)
            if not abort:
                self.finished.result(timeout=1)
                if self.process.returncode:
                    raise RuntimeError("豆包专用音频输出失败")
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.worker.shutdown(wait=True)


class DoubaoTranscriber:
    def __init__(self, runtime, isolated=False):
        app_dir = runtime.parent / "CommAgent.app"
        if not app_dir.is_dir():
            app_dir = runtime.parent / "PTT 对讲机测试.app"
        self.hotkey = app_dir / "Contents" / "Helpers" / "doubao_hotkey"
        self.isolated = isolated
        self.play = self.hotkey.with_name("play_doubao_feed") if isolated else runtime / "play_blackhole_sample"
        if not self.hotkey.is_file() or not self.play.is_file():
            raise RuntimeError("缺少豆包 Fn 或 BlackHole 回放工具")
        if self.invoke(self.hotkey, "--check", check=False).returncode != 0:
            raise RuntimeError("豆包 Fn 工具需要 macOS 辅助功能权限")
        sources = self.invoke(self.hotkey, "--sources").stdout
        if not any(line.startswith("Current input source: com.bytedance.inputmethod.doubaoime")
                   for line in sources.splitlines()):
            raise RuntimeError("请先将系统输入法切换为豆包")
        self.verify_routes()

    def verify_routes(self):
        if self.isolated:
            probe = self.invoke(self.play, "--probe", check=False)
            if probe.returncode:
                raise RuntimeError(probe.stderr.strip() or "豆包专用音频设备不可用")
        else:
            verify_audio_routes()

    def live_feed(self):
        return LiveAudioFeed(self.play)

    @staticmethod
    def invoke(*command, check=True, timeout=10):
        return subprocess.run(command, check=check, timeout=timeout,
                              capture_output=True, text=True)

    def dictate_in_target(self, audio, replaying, stopping, allow_ending=True,
                          check_unchanged=False, *, queued=False):
        """Replay a segment while the App operates the native IME in the chosen editor."""
        with tempfile.TemporaryDirectory(prefix="ptt-direct-") as directory:
            pcm = Path(directory) / "audio.pcm"
            pcm.write_bytes(audio.astype("<f4", copy=False).tobytes())
            self.verify_routes()
            marker = "PTT_DIRECT_RETRY_BEGIN" if check_unchanged else "PTT_DIRECT_BEGIN"
            print(marker, flush=True)
            if not self.wait_for_app(stopping, 8):
                return False
            duration = pcm.stat().st_size / 384_000
            started = time.monotonic()
            played = False
            try:
                if not stopping.wait(1.6):
                    ready = True
                    if check_unchanged:
                        print("PTT_DIRECT_RETRY_CHECK", flush=True)
                        ready = self.wait_for_app(stopping, 3)
                    if ready:
                        replaying.set()
                        try:
                            mode = "正在回放排队语音给豆包（Fn）" if queued else "正在回放给豆包"
                            print(f"{mode} · 请等待草稿确认", flush=True)
                            if self.isolated:
                                with pcm.open("rb") as stream:
                                    subprocess.run([self.play], stdin=stream, check=True, timeout=duration + 5)
                            else:
                                self.invoke(self.play, pcm, timeout=duration + 5)
                            played = True
                        finally:
                            replaying.clear()
                        print("音频回放结束 · 正在确认写入结果", flush=True)
                        if not queued:
                            stopping.wait(max(0, max(6.5, duration + 2.5) - (time.monotonic() - started)))
                        # The player already drains its output before returning. For queued clips,
                        # release Fn now and let the App wait for the editor text to settle.
            finally:
                marker = "PTT_DIRECT_END" if allow_ending and played else "PTT_DIRECT_END_MORE"
                print(marker, flush=True)
            acknowledged = self.wait_for_app(stopping, 18)
            return played and acknowledged

    @staticmethod
    def read_control_message():
        # Read only one line so the following acknowledgement cannot be hidden in a buffer.
        data = bytearray()
        while True:
            byte = os.read(sys.stdin.fileno(), 1)
            if not byte or byte == b"\n":
                return data.decode("ascii").strip()
            data.extend(byte)

    def wait_for_app_message(self, stopping, timeout, ignore_end=False, drain_audio=None, buffered_audio=None):
        until = time.monotonic() + timeout
        sources = [sys.stdin] if drain_audio is None else [sys.stdin, drain_audio]
        while not stopping.is_set() and time.monotonic() < until:
            ready, _, _ = select.select(sources, [], [], 0.2)
            if drain_audio is not None and drain_audio in ready:
                data = os.read(drain_audio.fileno(), 65536)
                if not data:
                    raise RuntimeError("BlackHole capture stopped")
                if buffered_audio is not None:
                    buffered_audio.extend(data)
            if sys.stdin in ready:
                message = self.read_control_message()
                if ignore_end and message == "END":
                    continue
                return message
        return ""

    def wait_for_app(self, stopping, timeout, ignore_end=False):
        return self.wait_for_app_message(stopping, timeout, ignore_end) == "OK"

    def transcribe(self, audio, replaying, stopping):
        with tempfile.TemporaryDirectory(prefix="ptt-doubao-") as directory:
            pcm = Path(directory) / "audio.pcm"
            pcm.write_bytes(audio.astype("<f4", copy=False).tobytes())
            text = self.listen(pcm, replaying, stopping)
            if text or stopping.is_set():
                return text
            print("豆包首次未返回文字 · 自动重试同一段", flush=True)
            return self.listen(pcm, replaying, stopping)

    def listen(self, pcm, replaying, stopping):
        target = "--ptt-editor"
        print("PTT_DOUBAO_PREPARE", flush=True)
        try:
            if not self.wait_for_editor(target):
                if stopping.is_set():
                    return ""
                print("PTT_DOUBAO_PREPARE", flush=True)
                if not self.wait_for_editor(target):
                    raise DictationFocusError("App 内听写框未取得焦点，本段未识别。请重说这一段。")
            if stopping.is_set():
                return ""
            verify_audio_routes()
            print("豆包正在听写 · 请等回放结束再按对讲键", flush=True)
            duration = pcm.stat().st_size / 384_000
            # The verified replay path holds Fn for at least 6.5 seconds, even for short words.
            hold = max(6.5, duration + 2.5)
            with subprocess.Popen([self.hotkey, "fn", "1", target, str(hold)],
                                  stdout=subprocess.DEVNULL) as hotkey:
                time.sleep(1.6)
                if hotkey.poll() is not None:
                    raise RuntimeError("启动豆包 Fn 听写失败")
                if not stopping.is_set():
                    replaying.set()
                    try:
                        print("正在回放给豆包 · 请等回放结束再按对讲键", flush=True)
                        result = self.invoke(self.play, pcm, timeout=hold + 3)
                        expected = f"playback bytes={pcm.stat().st_size}/{pcm.stat().st_size}"
                        if expected not in result.stdout:
                            raise RuntimeError("BlackHole 未完整回放这段语音")
                    finally:
                        replaying.clear()
                    print("回放结束 · 可以继续说下一段", flush=True)
                if hotkey.wait(timeout=hold + 2):
                    raise RuntimeError("豆包 Fn 听写未完成")
            for _ in range(25):
                if stopping.is_set():
                    return ""
                result = self.invoke(self.hotkey, "--read", target, check=False)
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()
                time.sleep(0.2)
            if result.returncode != 0:
                raise DictationFocusError("听写框失去焦点，本段未读回。请重说这一段。")
            return ""
        finally:
            print("PTT_DOUBAO_DONE", flush=True)

    def wait_for_editor(self, target):
        for _ in range(20):
            result = self.invoke(self.hotkey, "--read", target, check=False, timeout=2)
            if result.returncode == 0 and not result.stdout.strip():
                return True
            time.sleep(0.125)
        return False

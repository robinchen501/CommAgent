"""Read new Xiaomi Intercom clips and feed the Telemic input-only device."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import tempfile
import time

from ptt_doubao import DoubaoTranscriber
from ptt_group_channel import ADB, connected_devices

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / ".ptt-runtime"
CACHE = "/sdcard/Android/data/com.ifengyu.intercom/cache/speech"
VOLUME = ("cmd", "media_session", "volume", "--stream", "3")
FILE_ROW = re.compile(r"^\S+\s+\d+\s+\S+\s+\S+\s+(\d+)\s+.+\s(\d{10,20})$")
MAX_CLIP_BYTES = 256_000
PCM_BYTES_PER_SECOND = 48_000 * 4
# Telemic 0.8.0 local receiver protocol, mono native float32 at 48 kHz.
PCM_HEADER = b"RMIC\x01\x00\x00\x00"


def emulator():
    devices = connected_devices()
    if not devices:
        subprocess.run([ADB, "connect", "127.0.0.1:5555"], capture_output=True, timeout=5)
        devices = connected_devices()
    if len(devices) != 1:
        raise RuntimeError("请打开且只运行一个 BlueStacks 模拟器")
    return devices[0]


def adb(device, *args):
    return subprocess.run([ADB, "-s", device, *args], check=True, capture_output=True,
                          timeout=5).stdout


def media_volume(device):
    match = re.search(rb"volume is (\d+) in range \[0\.\.(\d+)\]", adb(device, "shell", *VOLUME, "--get"))
    if not match or not 0 <= int(match[1]) <= int(match[2]):
        raise RuntimeError("无法确认模拟器媒体音量")
    return int(match[1])


def set_volume(device, value):
    adb(device, "shell", *VOLUME, "--set", str(value))
    if media_volume(device) != value:
        raise RuntimeError("未能确认模拟器媒体音量已变更")


def restore_volume(device, journal, original):
    for attempt in range(3):
        try:
            # Respect a volume change made by the user while the session was running.
            if media_volume(device) == 0 and original != 0:
                set_volume(device, original)
            actual = media_volume(device)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            if attempt == 2:
                print(f"未能恢复模拟器音量 · 重新连接后再启动可重试恢复 {original}", flush=True)
                raise
            time.sleep(0.4)
        else:
            journal.unlink()
            print(f"模拟器媒体音量：{actual}（监听已结束）", flush=True)
            return


@contextmanager
def muted_emulator(device):
    journal = RUNTIME / "telemic-volume.json"
    if journal.exists():
        previous = json.loads(journal.read_text())
        if previous["device"] != device:
            raise RuntimeError("尚有另一个模拟器的待恢复音量 · 请先连接原模拟器")
        restore_volume(device, journal, previous["volume"])
    original = media_volume(device)
    temporary = journal.with_suffix(".tmp")
    temporary.write_text(json.dumps({"device": device, "volume": original}))
    temporary.replace(journal)
    try:
        set_volume(device, 0)
        yield
    finally:
        restore_volume(device, journal, original)


def scan(device):
    rows = adb(device, "shell", "ls", "-l", CACHE).decode().splitlines()
    return {match[2]: int(match[1]) for row in rows if (match := FILE_ROW.fullmatch(row))}


def app_message(timeout):
    if not select.select([sys.stdin], [], [], timeout)[0]:
        return None
    message = DoubaoTranscriber.read_control_message()
    if not message:
        raise BrokenPipeError("PTT App 已关闭控制通道")
    return message


def app_reply(message, bridge):
    """Only final capture passes a bridge. PREPARE never counts as capture OK."""
    if message and message.startswith("REPLY_PREPARE:"):
        if bridge:
            bridge.prepare(message[len("REPLY_PREPARE:"):])
        return None
    if message and message.startswith("OK:"):
        if bridge:
            bridge.submitted(message[3:])
        return True
    if message in ("OK", "SKIP", "NO_TEXT"):
        if bridge:
            bridge.cancel()
        return message == "OK"


def wait_for_app(stopping, seconds, bridge=None):
    deadline = time.monotonic() + seconds
    while not stopping.is_set() and time.monotonic() < deadline:
        result = app_reply(app_message(0.2), bridge)
        if result is not None:
            return result
    return False


def decode_clip(raw):
    # Reuse the verified AMR-NB decoder. Temporary files never leave the Mac.
    sys.path.insert(0, str(ROOT / "evidence-stage1"))
    try:
        from decode_opencore import HEADER, decode
    finally:
        sys.path.pop(0)
    with tempfile.TemporaryDirectory(prefix="ptt-telemic-") as directory:
        source = Path(directory) / "clip.amr"
        wav = source.with_suffix(".wav")
        source.write_bytes(raw if raw.startswith(HEADER) else HEADER + raw)
        decode(RUNTIME / "lib/libopencore-amrnb.0.dylib", source, wav)
        return subprocess.run([ADB.with_name("ffmpeg"), "-nostdin", "-v", "error",
                               "-i", wav, "-ar", "48000", "-ac", "1", "-f", "f32le", "pipe:1"],
                              capture_output=True, check=True, timeout=10).stdout


def dictate(pcm, observed, stopping, bridge=None):
    print("PTT_HANDSFREE_BEGIN", flush=True)
    if not wait_for_app(stopping, 10):
        print("输入框或豆包未就绪 · 已跳过本段", flush=True)
        return
    sent = False
    try:
        if stopping.wait(0.6):
            return
        print(f"开始送入 Telemic · 缓存检测后 {time.monotonic() - observed:.2f} 秒", flush=True)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stream:
            stream.connect(("127.0.0.1", 47811))
            started = time.monotonic()
            for offset in range(0, len(pcm), 1920):
                if stopping.is_set() or app_message(0) == "END":
                    break
                samples = pcm[offset:offset + 1920]
                stream.send(PCM_HEADER + samples)
                stopping.wait(max(0, started + (offset + len(samples)) / PCM_BYTES_PER_SECOND
                                  - time.monotonic()))
        sent = not stopping.wait(0.55)
    finally:
        if not stopping.is_set():
            print("PTT_DIRECT_END" if sent else "PTT_DIRECT_END_MORE", flush=True)
    if not stopping.is_set() and not wait_for_app(stopping, 18, bridge=bridge):
        print("豆包未确认写入 · 监听继续", flush=True)


def run_telemic(stopping):
    if (RUNTIME / "avd-lab/use-live").is_file():
        from ptt_android_live import run_android_live

        run_android_live(stopping)
        return
    helpers = ROOT / "CommAgent.app/Contents/Helpers"
    if not helpers.is_dir():
        helpers = ROOT / "PTT 对讲机测试.app/Contents/Helpers"
    health = DoubaoTranscriber.invoke(helpers / "play_doubao_feed", "--probe-telemic", check=False)
    if health.returncode:
        raise RuntimeError("未检测到纯输入 Telemic 设备 · 请先安装驱动")
    select = DoubaoTranscriber.invoke(helpers / "doubao_hotkey", "--select-doubao", check=False)
    if select.returncode == 0:
        if "Switched" in (select.stdout or ""):
            print("已自动切换系统输入法为豆包", flush=True)
    elif select.returncode == 2:
        raise RuntimeError("未检测到豆包输入法 · 请先安装豆包输入法 macOS 版，并在豆包设置中选择 Telemic 麦克风")
    elif select.returncode == 3:
        raise RuntimeError("已安装豆包输入法但未启用 · 请在「系统设置 → 键盘 → 输入法」中添加豆包输入法")
    else:
        raise RuntimeError("未能自动切换到豆包输入法 · 请手动切换为豆包，并在豆包设置中选择 Telemic")
    device = emulator()
    if not (RUNTIME / "lib/libopencore-amrnb.0.dylib").is_file():
        raise RuntimeError("缺少 AMR-NB 解码库 · 请按项目交接准备运行目录")
    # The journal must be handled even if no new clip arrives.
    with muted_emulator(device):
        seen = set(scan(device))
        pending = {}
        check_volume_at = time.monotonic() + 2
        print("READY · BlueStacks 已静音，等待小米对讲机语音缓存", flush=True)
        while not stopping.is_set():
            app_message(0.25)
            files = scan(device)
            now = time.monotonic()
            if now >= check_volume_at:
                if media_volume(device) != 0:
                    raise RuntimeError("模拟器音量被调高 · 已停止隔离监听")
                check_volume_at = now + 2
            for name in pending.keys() - files.keys():
                del pending[name]
            for name, size in sorted(files.items(), key=lambda item: int(item[0])):
                if stopping.is_set():
                    break
                if name in seen:
                    continue
                if name not in pending:
                    print("检测到新的语音缓存", flush=True)
                    pending[name] = now, size, now
                observed, last_size, changed = pending[name]
                if size != last_size:
                    pending[name] = observed, size, now
                if now - changed < 0.75 or (size <= 8 and now - observed < 5):
                    break
                if size <= 8:
                    print("语音缓存为空 · 已跳过", flush=True)
                elif size > MAX_CLIP_BYTES:
                    print("语音缓存超过支持大小 · 已跳过", flush=True)
                else:
                    raw = adb(device, "exec-out", "cat", f"{CACHE}/{name}")
                    if len(raw) != size or scan(device).get(name) != size:
                        break
                    try:
                        pcm = decode_clip(raw)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        print("无法解码本段语音缓存 · 已跳过", flush=True)
                    else:
                        if pcm and not stopping.is_set():
                            print(f"语音缓存可用 · 文件大小已稳定 · {time.monotonic() - observed:.2f} 秒", flush=True)
                            dictate(pcm, observed, stopping)
                seen.add(name)
                del pending[name]

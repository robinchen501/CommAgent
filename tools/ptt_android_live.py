"""Stream real-time PCM from the Android 35 lab emulator (scrcpy raw) into Telemic."""

import os

os.environ.setdefault("GRPC_VERBOSITY", "ERROR")
os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "0")

from collections import deque
from contextlib import contextmanager
import json
from pathlib import Path
import re
import secrets
import select
import socket
import subprocess
import threading
import time

import numpy as np

from commvm.own_floor import ExactFloor, FloorPermit, frame as floor_frame, member as floor_member, scope_and_clock
from ptt_group_channel import invalidate_group_tap_cache, read_lab_channel, switch_lab_group
from ptt_telemic import CACHE, PCM_BYTES_PER_SECOND, PCM_HEADER, app_message, app_reply, decode_clip, dictate, wait_for_app
from ptt_to_codex import PTTChime, PTT_RELEASE_GUARD_FRAMES

import os
import shutil

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / ".ptt-runtime"
TARGETS_FILE = RUNTIME / "targets.json"
LAB = RUNTIME / "voice-lab/api35"


def _resolve_adb():
    candidates = [LAB / "sdk/platform-tools/adb"]
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_key)
        if val:
            candidates.append(Path(val) / "platform-tools/adb")
    candidates.append(Path.home() / "Library/Android/sdk/platform-tools/adb")
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    found = shutil.which("adb")
    return Path(found) if found else candidates[0]


LAB_ADB = _resolve_adb()
SCRCPY_SERVER = RUNTIME / "scrcpy/scrcpy-server-v3.3.4"
from ptt_group_channel import LAB_PORT, LAB_SERIAL

# scrcpy raw audio: 48 kHz, stereo, signed 16-bit little-endian (4 bytes per stereo frame).
FRAME_SAMPLES = 960  # 20 ms
RAW_FRAME_BYTES = FRAME_SAMPLES * 4  # 3,840 bytes (stereo s16le)
TELEMIC_PACKET_BYTES = 1920  # 10 ms mono float32 (480 samples)
# remote_submix at 13/15 produces peaks around ~2,400/32,768; 3.5x brings speech to ~-12 dBFS.
PCM_GAIN = 3.5
VOICE_RMS_THRESHOLD = 0.005
MIN_TRIGGER_FRAMES = 3  # 60 ms
PRE_ROLL_FRAMES = 25  # 500 ms
SILENCE_END_SECONDS = 4.0
PTT_HELD_SILENCE_SECONDS = 8.0
DOUBAO_REARM_COOLDOWN_SECONDS = 0.25
PRE_SPEECH_IDLE_SECONDS = 2.0
MAX_UTTERANCE_SECONDS = 120.0
DOUBAO_ARM_LEAD_SECONDS = 0.35
DOUBAO_EVENT_LEAD_SECONDS = 0.22
DOUBAO_COLD_IDLE_SECONDS = 300.0
DOUBAO_COLD_ARM_LEAD_SECONDS = 0.50
CATCHUP_THRESHOLD_BYTES = int(0.30 * PCM_BYTES_PER_SECOND)
CATCHUP_SPEED = 1.20
RECONNECT_BACKOFF_SECONDS = (1.0, 2.0, 4.0, 5.0, 10.0)
OFFLINE_BACKOFF_SECONDS = (2.0, 5.0, 10.0, 15.0)
OFFLINE_REMINDER_SECONDS = 300.0
GROUP_SWITCH_DEBOUNCE_SECONDS = 0.25
CHANNEL_SWITCH_COALESCE_SECONDS = 0.35
SPEAK_STARTED_RE = re.compile(
    r"onSpeakEvent\s*:SpeakEvent\{.*?_groupName='([^']+)'.*?sid=(\d+).*?_speakType=MEMBER_STARTED"
)
SPEAK_STOPPED_RE = re.compile(
    r"onSpeakEvent\s*:SpeakEvent\{.*?_groupName='([^']+)'.*?_speakType=(?:MEMBER_STOPED|STOP_PLAYING)"
)
CACHE_DONE_RE = re.compile(
    r"ExternalMsgHelper taskEnd->task:.*?/cache/speech/(\d+),\s*cause:\s*COMPLETED"
)
MEMBER_LIST_RE = re.compile(
    r"GroupHelper onMemberListEvent:\s*MemberList>Group\{.*?name='([^']+)'.*?member_ingroup=(\d+)"
)
CURRENT_GROUP_RE = re.compile(
    r"GroupHelper onGroupEvent:\s*GroupEvent\{group=Group\{.*?name='([^']+)'.*?\},\s*type=CURRENT"
)


class GroupFollowMonitor:
    """Watch Android 35 Xiaomi Intercom logcat for cross-group channel/speak events and cached first clips."""

    def __init__(self, *, strict_manual=False):
        self._lock = threading.Lock()
        self._strict_manual = strict_manual
        self._pending_switch = None  # (group_name, sid, monotonic_ts)
        self._pending_press = None  # (group_name, sid, monotonic_ts)
        self._last_stop_at = 0.0
        self._last_stop_group = None
        self._current_group_event = None  # (group_name, monotonic_ts)
        self._completed_sids = deque(maxlen=256)
        self._last_switch_at = 0.0
        self._active_group = None
        self._last_press = None
        self.reply_muted = None
        self._reply_press = None
        self._last_reply_loss = None
        self._own_floor = None
        self._vendor_member = None
        self._targets_mtime = None
        self._keywords = ("codex", "antigravity")
        self._proc = None
        self._stop = threading.Event()
        self._thread = None

    def _reload_keywords(self):
        try:
            stat = TARGETS_FILE.stat()
            if stat.st_mtime == self._targets_mtime:
                return self._keywords
            data = json.loads(TARGETS_FILE.read_text(encoding="utf-8"))
            keywords = tuple(
                str(item.get("channelKeyword", "")).strip().lower()
                for item in data
                if isinstance(item, dict) and str(item.get("channelKeyword", "")).strip()
            )
            self._targets_mtime = stat.st_mtime
            if keywords:
                self._keywords = keywords
        except (OSError, ValueError):
            pass
        return self._keywords

    def _is_known_target(self, group_name):
        lower = group_name.strip().lower()
        return any(keyword in lower for keyword in self._reload_keywords())

    def start(self):
        command = [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL]
        logcat = ["logcat", "-T", "1", "-s", "LogUtils-A:D", "LogUtils-A:I"]
        if self._strict_manual:
            def adb(*args):
                return subprocess.check_output(command+list(args), timeout=3,
                                               stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            source = scope_and_clock(adb)
            if source is not None:
                self._own_floor = ExactFloor(source[0])
                # Native request/result and Java member echoes must be observed
                # in one ordered stream with process and Android UID attribution.
                logcat = ["logcat", "-b", "main", "-b", "events", "-v", "epoch", "-v", "uid", "-T", "1", "-s",
                          "LogUtils-A:I", "PocSpeakManager:D", "session:D", "am_proc_start:I", "am_proc_died:I"]
        self._proc = subprocess.Popen(
            command+logcat,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
        )
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self):
        try:
            assert self._proc is not None and self._proc.stdout is not None
            for line in self._proc.stdout:
                if self._stop.is_set():
                    break
                header = floor_frame(line) if self._own_floor is not None else None
                if header and header.tag in ("am_proc_start", "am_proc_died"):
                    with self._lock:
                        if self._own_floor.process_event(header):
                            self._lose_floor("local_floor_unproven")
                    continue
                if header and header.tag in ("PocSpeakManager", "session"):
                    with self._lock:
                        if self._own_floor.native(header):
                            self._lose_floor("local_floor_unproven")
                    continue
                match = SPEAK_STARTED_RE.search(line)
                if match:
                    group_name, sid = match.group(1).strip(), match.group(2)
                    now = time.monotonic()
                    with self._lock:
                        proof = self._own_floor
                        observed = floor_member(header, group_name, sid)
                        if proof is not None and proof.lease is not None:
                            # This suppresses at most one positively granted self
                            # echo. Missing, competing, replayed, or foreign events
                            # still revoke the original source immediately.
                            if (self.reply_muted == group_name and self._reply_press is proof.lease.original_press
                                    and self._active_group == group_name and proof.exact_echo(header, observed)):
                                continue
                            self._lose_floor("same_group_new_press" if group_name == self._active_group else "group_changed")
                        if self.reply_muted == group_name:
                            if self._strict_manual and (group_name, sid) != self._last_press:
                                if self._reply_press is not None:
                                    self._last_reply_loss = (self._reply_press, 'same_group_new_press')
                                self._reply_press = None
                            continue
                        if (group_name, sid) != self._last_press:
                            self._last_press = self._reply_press = (group_name, sid)
                            self._vendor_member = (observed if proof is not None and header is not None
                                                   and header.actor == proof.scope else None)
                            self._last_reply_loss = None
                            self._pending_press = (group_name, sid, now)
                        if self._is_known_target(group_name):
                            self._pending_switch = (group_name, sid, now)
                    continue
                stopped = SPEAK_STOPPED_RE.search(line)
                if stopped:
                    with self._lock:
                        proof = self._own_floor
                        if proof is not None and proof.lease is not None and proof.lease.echoed:
                            # Never keep injecting after the witnessed floor ended.
                            # STOP_PLAYING for the preceding receive path is not a floor-end.
                            if "_speakType=MEMBER_STOPED" in line:
                                self._lose_floor("local_floor_unproven")
                        self._last_stop_at = time.monotonic()
                        self._last_stop_group = stopped.group(1).strip()
                    continue
                done = CACHE_DONE_RE.search(line)
                if done:
                    with self._lock:
                        self._completed_sids.append(done.group(1))
                    continue
                curr = CURRENT_GROUP_RE.search(line)
                if curr:
                    with self._lock:
                        channel = curr.group(1).strip()
                        self._invalidate_other_group(channel)
                        self._current_group_event = (channel, time.monotonic())
                    continue
                member = MEMBER_LIST_RE.search(line)
                if member:
                    group_name = member.group(1).strip()
                    ingroup = int(member.group(2))
                    if ingroup == 0:
                        with self._lock:
                            if (
                                self._pending_switch
                                and self._pending_switch[1] is None
                                and self._pending_switch[0].lower() == group_name.lower()
                            ):
                                self._pending_switch = None
                        continue
                    if self._strict_manual and ingroup >= 1:
                        with self._lock:
                            self._invalidate_other_group(group_name)
                    if ingroup >= 1 and self._is_known_target(group_name):
                        now = time.monotonic()
                        with self._lock:
                            # Ignore self-echo from the group the simulator is already in, switching to,
                            # or just entered via CURRENT_GROUP_RE (e.g. a brief mis-tap before retry).
                            if self._active_group and group_name.lower() == self._active_group.lower():
                                continue
                            if (
                                self._current_group_event
                                and self._current_group_event[0].lower() == group_name.lower()
                                and (now - self._current_group_event[1]) < 1.5
                            ):
                                continue
                            # Invalidate immediately, even if the UI coalesces B -> A.
                            self._invalidate_other_group(group_name)
                            # Do not overwrite a pending speak-triggered switch that carries a clip sid.
                            if not self._pending_switch or self._pending_switch[0].lower() != group_name.lower():
                                self._pending_switch = (group_name, None, now)
                    continue
        except OSError:
            pass

    def _lose_floor(self, reason):
        # Caller holds _lock. The grant is never a replacement for the source token.
        if self._own_floor is not None:
            self._own_floor.fail()
        if self._reply_press is not None:
            self._last_reply_loss = (self._reply_press, reason)
        self._reply_press = None

    def tx_floor(self, token, group):
        return FloorPermit(self, token, group)

    def arm_own_floor(self, token, group, scope, clock):
        with self._lock:
            if (self._own_floor is None or self._vendor_member is None
                    or self._reply_press is not token or self._active_group != group
                    or self.reply_muted != group or self._vendor_member.group != group
                    or self._stop.is_set() or self._thread is None or not self._thread.is_alive()
                    or (self._pending_switch and self._pending_switch[0] != group)):
                return None
            return self._own_floor.begin(token, self._vendor_member, clock, scope)

    def own_floor_ready(self, lease, scope=None):
        with self._lock:
            proof = self._own_floor
            return (proof is not None and lease is not None and proof.ready(lease)
                    and (scope is None or proof.scope == scope)
                    and not self._stop.is_set() and self._thread is not None and self._thread.is_alive()
                    and self._reply_press is lease.original_press and self._active_group == lease.target.group)

    def close_own_floor(self, lease):
        with self._lock:
            if self._own_floor is not None:
                self._own_floor.close(lease)

    def _invalidate_other_group(self, group):
        # Caller holds _lock. Returning to the old group must not revive a press.
        if self._reply_press and self._reply_press[0] != group:
            if self._strict_manual:
                self._lose_floor('group_changed')
            else:
                self._reply_press = None

    def reply_loss(self, token):
        """Explanatory metadata only; the original validity test is independent."""
        with self._lock:
            lost = self._last_reply_loss
            return lost[1] if lost is not None and lost[0] is token else None

    def reply_current(self, group, sid):
        """Return this press's identity, not just equality of potentially reused SIDs."""
        with self._lock:
            if (self._active_group == group and self._reply_press == (group, sid)
                    and not self._stop.is_set() and self._thread.is_alive()
                    and (not self._pending_switch or self._pending_switch[0] == group)):
                return self._reply_press

    def active_group_is(self, group):
        with self._lock:
            return (self._active_group == group and not self._stop.is_set()
                    and self._thread is not None and self._thread.is_alive()
                    and (not self._pending_switch or self._pending_switch[0] == group))

    def set_active_group(self, group_name):
        with self._lock:
            self._active_group = group_name.strip() if group_name else None
            self._invalidate_other_group(self._active_group)

    def pop_switch_request(self, current_group):
        now = time.monotonic()
        with self._lock:
            if not self._pending_switch:
                return None
            group_name, sid, ts = self._pending_switch
            if current_group and group_name.lower() == current_group.strip().lower():
                self._pending_switch = None
                return None
            # Coalesce rapid multi-click channel hops (e.g. codex -> Antigravity -> muse)
            # before triggering UI clicks, while keeping voice-triggered switches instant.
            if sid is None and now - ts < CHANNEL_SWITCH_COALESCE_SECONDS:
                return None
            if now - self._last_switch_at < GROUP_SWITCH_DEBOUNCE_SECONDS:
                return None
            self._pending_switch = None
            if self._pending_press and self._pending_press[1] == sid:
                self._pending_press = None
            return group_name, sid

    def mark_switch_succeeded(self):
        with self._lock:
            self._last_switch_at = time.monotonic()
            # pop_switch_request already consumed its own sid. Keep any newer press.

    def wait_current_group(self, target_group, since_ts, timeout=1.2, fail_fast_other=False):
        wanted = target_group.strip().lower()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                evt = self._current_group_event
            if evt and evt[1] >= since_ts:
                if wanted == evt[0].strip().lower():
                    return True
                if fail_fast_other:
                    return False
            time.sleep(0.03)
        return False

    def has_new_press_since(self, ignore_sid, current_group):
        with self._lock:
            if not self._pending_press:
                return False
            group_name, sid, _ = self._pending_press
            if sid == ignore_sid:
                return False
            return not current_group or group_name.lower() == current_group.strip().lower()

    def pop_same_group_press(self, current_group):
        now = time.monotonic()
        with self._lock:
            if not self._pending_press:
                return None
            group_name, sid, ts = self._pending_press
            if now - ts > 6.0:
                self._pending_press = None
                return None
            if current_group and group_name.lower() != current_group.strip().lower():
                return None
            self._pending_press = None
            return group_name, sid, ts

    def stopped_since(self, since_ts, current_group):
        with self._lock:
            if self._last_stop_at <= since_ts:
                return False
            if current_group and self._last_stop_group:
                return self._last_stop_group.lower() == current_group.strip().lower()
            return True

    def is_clip_ready(self, sid):
        with self._lock:
            return sid in self._completed_sids

    def close(self):
        self._stop.set()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()


def _read_lab_clip(sid):
    return subprocess.run(
        [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "exec-out", "cat", f"{CACHE}/{sid}"],
        check=True, capture_output=True, timeout=6,
    ).stdout


def lab_adb(*args, timeout=8):
    return subprocess.run(
        [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, *args],
        check=True, capture_output=True, text=True, timeout=timeout,
    ).stdout


class EmulatorUnavailableError(RuntimeError):
    """Raised when the target Android 35 emulator is not running or not ready via adb."""

    def __init__(self, state, detail=""):
        self.state = state
        self.detail = detail
        if state == "missing":
            msg = f"模拟器 {LAB_SERIAL} 未运行"
        elif state == "no_adb":
            msg = "未找到实验模拟器 adb 工具"
        elif state == "timeout":
            msg = f"模拟器 {LAB_SERIAL} ADB 响应超时"
        else:
            msg = f"模拟器 {LAB_SERIAL} 状态异常（{state}）"
        if detail:
            msg = f"{msg}：{detail}"
        super().__init__(msg)


def emulator_adb_state(timeout=3):
    """Return 'device' when LAB_SERIAL is ready, or a short non-ready state string."""
    if not LAB_ADB.is_file():
        return "no_adb"
    try:
        res = subprocess.run(
            [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "get-state"],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except OSError:
        return "error"
    if res.returncode == 0:
        state = (res.stdout or "").strip()
        return state or "unknown"
    err = (res.stderr or res.stdout or "").strip().lower()
    if "not found" in err or "no devices" in err:
        return "missing"
    if "offline" in err:
        return "offline"
    if "unauthorized" in err:
        return "unauthorized"
    return "missing"


def _format_stream_error(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        err = (exc.stderr or exc.stdout or "").strip()
        if err:
            first = " ".join(err.splitlines()[0].split())
            if len(first) > 120:
                first = first[:117] + "..."
            return first
        cmd = exc.cmd if isinstance(exc.cmd, (list, tuple)) else []
        subcmd = next((str(a) for a in cmd if a in ("push", "forward", "shell", "exec-out", "get-state")), "adb")
        return f"adb {subcmd} 失败（退出码 {exc.returncode}）"
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"adb 命令超时（{exc.timeout}s）"
    text = str(exc).strip()
    return text or type(exc).__name__


def submix_volume():
    """Read current remote_submix(8000) volume index under STREAM_MUSIC, or None if unavailable."""
    out = lab_adb("shell", "dumpsys", "audio", timeout=8)
    section = re.search(r"- STREAM_MUSIC:(.*?)(?:\n- STREAM_|\Z)", out, flags=re.S)
    if not section:
        return None
    block = section.group(1)
    if not (re.search(r"(?m)^\s*Devices: remote_submix\(8000\)\s*$", block)
            and re.search(r"(?m)^\s*Current:.*?\b2 \(speaker\): 0(?:,|$)", block)):
        return None
    if re.search(r"(?m)^\s*Muted(?: Internally)?: true\s*$", block):
        return 0
    match = re.search(r"8000\s*\(remote_submix\):\s*(\d+)", block)
    if match:
        return int(match.group(1))
    fallback = re.search(r"streamVolume:(\d+)", block)
    return int(fallback.group(1)) if fallback else None


def ensure_submix_volume(min_level=13):
    """Ensure Android 35 remote_submix media volume is high enough for clean PCM capture."""
    current = submix_volume()
    if current is None or current == 0 or current >= min_level:
        return current
    for _ in range(10):
        lab_adb("shell", "input", "keyevent", "24", timeout=5)
        updated = submix_volume()
        if updated is None or updated == 0 or updated >= min_level:
            return updated
        if updated is not None and current is not None and updated == current:
            break
        current = updated
    return current


# One immutable silent frame has the same byte length in both formats.
_SILENT_FRAME = bytes(RAW_FRAME_BYTES)


def s16_stereo_to_f32_mono(raw_bytes, gain=PCM_GAIN):
    """Convert 48 kHz stereo s16le bytes into 48 kHz mono float32 array, bytes, and rms."""
    if raw_bytes == _SILENT_FRAME and gain == PCM_GAIN:
        return np.zeros(FRAME_SAMPLES, dtype=np.float32), _SILENT_FRAME, 0.0
    stereo = np.frombuffer(raw_bytes, dtype="<i2").reshape(-1, 2)
    # Widen before addition so two full-scale samples cannot overflow int16.
    mono = np.add(stereo[:, 0], stereo[:, 1], dtype=np.float32)
    mono *= gain / 65536.0
    np.clip(mono, -0.95, 0.95, out=mono)
    rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
    return mono, mono.astype("<f4", copy=False).tobytes(), rms


@contextmanager
def scrcpy_raw_pcm_stream():
    if not LAB_ADB.is_file():
        raise RuntimeError("未找到实验模拟器 adb 工具")
    if not SCRCPY_SERVER.is_file():
        raise RuntimeError("未找到 scrcpy-server-v3.3.4")

    scid = f"{secrets.randbits(31):08x}"
    remote = f"/data/local/tmp/ptt-scrcpy-{scid}.jar"
    port = None
    server = None
    stream = None
    pushed = False
    try:
        lab_adb("push", str(SCRCPY_SERVER), remote, timeout=15)
        pushed = True
        port = lab_adb("forward", "tcp:0", f"localabstract:scrcpy_{scid}").strip()
        server = subprocess.Popen(
            [
                str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell",
                f"CLASSPATH={remote}", "app_process", "/",
                "com.genymobile.scrcpy.Server", "3.3.4",
                f"scid={scid}", "tunnel_forward=true",
                "video=false", "audio=true", "control=false",
                "audio_source=output", "audio_codec=raw", "raw_stream=true",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 10.0
        initial = b""
        while time.monotonic() < deadline:
            candidate = None
            try:
                candidate = socket.create_connection(("127.0.0.1", int(port)), timeout=2.0)
                candidate.settimeout(2.0)
                initial = candidate.recv(4096)
                if len(initial) >= 16:
                    stream = candidate
                    stream.setblocking(False)
                    break
            except OSError:
                pass
            if candidate is not None:
                candidate.close()
            time.sleep(0.15)
        if stream is None:
            raise RuntimeError("未能从 emulator-5588 建立 scrcpy 实时 PCM 流")
        yield stream, LivePCMBuffer(initial)
    finally:
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
        if port:
            subprocess.run(
                [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "forward", "--remove", f"tcp:{port}"],
                capture_output=True, timeout=5,
            )
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
        if pushed:
            subprocess.run(
                [str(LAB_ADB), "-P", LAB_PORT, "-s", LAB_SERIAL, "shell", "rm", "-f", remote],
                capture_output=True, timeout=5,
            )


class LivePCMBuffer(bytearray):
    """Track actual socket waits per session, excluding time spent in other work."""

    waited = 0.0
    warned = False

    def observe(self, complete, seconds):
        if complete:
            if self.warned:
                print("CommVM 入站音频帧已恢复", flush=True)
            self.waited = 0.0
            self.warned = False
        else:
            self.waited += seconds
            if not self.warned and self.waited >= 2.0:
                self.warned = True
                print("CommVM 入站等待超过 2 秒 · 未收到完整音频帧", flush=True)


def drain_raw_frames(stream, raw_pending, timeout=0.05):
    """Read available bytes from scrcpy socket and return list of complete 20 ms raw frames."""
    started = time.monotonic()
    readable, _, _ = select.select([stream], [], [], timeout)
    if readable:
        chunk = stream.recv(32768)
        if not chunk:
            raise RuntimeError("emulator-5588 实时 PCM 连接已断开")
        raw_pending.extend(chunk)
    frames = []
    while len(raw_pending) >= RAW_FRAME_BYTES:
        frames.append(bytes(raw_pending[:RAW_FRAME_BYTES]))
        del raw_pending[:RAW_FRAME_BYTES]
    if isinstance(raw_pending, LivePCMBuffer):
        raw_pending.observe(bool(frames), min(timeout, time.monotonic() - started))
    return frames


def wait_for_app_draining(stream, raw_pending, stopping, seconds, capture_frames=None, bridge=None):
    """Wait for PTT App reply while continuously draining scrcpy so TCP never stalls."""
    deadline = time.monotonic() + seconds
    while not stopping.is_set() and time.monotonic() < deadline:
        for raw in drain_raw_frames(stream, raw_pending, timeout=0.02):
            if capture_frames is not None:
                mono, pcm, rms = s16_stereo_to_f32_mono(raw)
                capture_frames.append((mono, pcm, rms))
        result = app_reply(app_message(0), bridge)
        if result is not None:
            return result
    return False


def strip_leading_chime_frames(frames):
    """Drop leading 879 Hz press-chime frames while preserving all speech onset frames."""
    items = list(frames)
    index = 0
    dropped = 0
    while index < len(items) and dropped < 6:
        mono, _, rms = items[index]
        if rms < VOICE_RMS_THRESHOLD:
            index += 1
            continue
        if PTTChime.is_tone_frame(mono, rms):
            dropped += 1
            index += 1
            continue
        break
    return items[index:] if dropped else items


def dictation_end_event(voiced_frames):
    # Even a single voiced frame can belong to a short command. Swift checks
    # the new, stable text and editor focus before acting on an ending.
    return "PTT_DIRECT_END_EMPTY" if voiced_frames == 0 else "PTT_DIRECT_END"


def _stream_session(stopping, idle_seconds, silence_frames_limit, pre_speech_frames_limit, max_frames_limit):
    dot_group = os.environ.get("COMMVM_MANUAL_DOT")
    inbound_dot = bool(dot_group) and os.environ.get("COMMVM_DOT_INBOUND") == "1"
    monitor = GroupFollowMonitor(strict_manual=bool(dot_group) and not inbound_dot).start()
    bridge = None
    try:
        auto_binding = os.environ.get("COMMVM_ARMED")
        if dot_group:
            from commvm.manual_dot import ManualDotBridge, group_name
            # Do not fall back to any automatic route when manual mode was selected.
            if group_name(dot_group) and not auto_binding:
                bridge = ManualDotBridge(RUNTIME, stopping, monitor, dot_group,
                                         early_check=os.environ.get("COMMVM_DOT_EARLY_CHECK") == "1",
                                         inbound=inbound_dot, plan_hash=os.environ.get("COMMVM_DOT_PLAN"))
        elif auto_binding:
            from commvm.live_reply import load_bridge
            bridge = load_bridge(RUNTIME, stopping, monitor, auto_binding)
        if bridge and not inbound_dot:
            try:
                cert = RUNTIME / "voice-lab/tx-profile/cert"
                subprocess.run(["/usr/bin/openssl","x509","-checkend","60","-noout","-in",str(cert)],
                               check=True,timeout=2,capture_output=True)
                from commvm.radio_tx import controller, CAPTURE_WARMUP
                bridge.check_sources()
                with controller(RUNTIME):
                    print(f"CommVM 已绑定 · 双向 TLS 已连接 · 录音等待 {CAPTURE_WARMUP*1000:.0f} 毫秒",flush=True)
            except Exception as exc:
                print(f"CommVM 聊天或连接检查失败 · {type(exc).__name__} · 仅保留入站",flush=True)
                bridge.close()
                bridge = None
        current_group = read_lab_channel().get("name")
        monitor.set_active_group(current_group)
        with scrcpy_raw_pcm_stream() as (stream, raw_pending), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            level = ensure_submix_volume()
            if not level:
                raise RuntimeError("CommVM 入站静音或路由异常，请检查媒体静音与扬声器隔离")
            print(f"Android 35 remote_submix 媒体音量：{level}/15", flush=True)
            udp.connect(("127.0.0.1", 47811))
            pre_roll = deque(maxlen=PRE_ROLL_FRAMES)
            active_streak = 0
            pending_switch_press = None
            last_dictation_at = 0.0
            zero_voice_event_streak = 0
            last_rejoin_at = 0.0
            print("READY · Android 35 实时取音（emulator-5588 → Telemic），等待群语音", flush=True)

            while not stopping.is_set():
                message = app_message(0)
                if bridge and dot_group:
                    bridge.command(message, current_group)
                elif bridge and message and message.startswith("CODEX_DOT_REPLY:") and hasattr(bridge, "inline_dot_reply"):
                    bridge.inline_dot_reply(message, current_group)
                elif bridge and message and message.startswith("CODEX_DOT_PUSH:") and hasattr(bridge, "inline_dot_push"):
                    bridge.inline_dot_push(message, current_group)
                if bridge:
                    if bridge.busy(current_group):
                        monitor.reply_muted = current_group
                        pre_roll.clear()
                        active_streak = 0
                        drain_raw_frames(stream, raw_pending, timeout=.05)
                        continue
                    monitor.reply_muted = None
                switch_req = monitor.pop_switch_request(current_group)
                if switch_req is not None:
                    pending_switch_press = None
                    if bridge:
                        bridge.cancel()
                    target_group, first_sid = switch_req
                    monitor.set_active_group(target_group)
                    reason_label = "新语音" if first_sid else "频道切入"
                    # Switch the macOS target app in parallel with Android group UI switching
                    # so window focus follows the walkie-talkie knob without waiting for uiautomator.
                    print(f"检测到「{target_group}」群{reason_label} · 正在切换群聊", flush=True)
                    print(f"PTT_SWITCH_GROUP:{target_group}", flush=True)
                    switch_started_at = time.monotonic()
                    tapped = switch_lab_group(
                        target_group,
                        known_in_group=bool(current_group),
                        skip_confirm=True,
                        use_cache=True,
                    )
                    confirmed = tapped and monitor.wait_current_group(
                        target_group, switch_started_at, timeout=0.7, fail_fast_other=True
                    )
                    if not confirmed:
                        invalidate_group_tap_cache()
                        retry_started_at = time.monotonic()
                        tapped = switch_lab_group(
                            target_group,
                            known_in_group=bool(tapped),
                            skip_confirm=True,
                            use_cache=False,
                        )
                        confirmed = tapped and monitor.wait_current_group(target_group, retry_started_at, timeout=1.0)
                        if not confirmed and tapped:
                            confirmed = (read_lab_channel().get("name") or "").strip().lower() == target_group.strip().lower()
                    switched = wait_for_app_draining(stream, raw_pending, stopping, 8.0)
                    if confirmed:
                        monitor.mark_switch_succeeded()
                        current_group = target_group
                        zero_voice_event_streak = 0
                        pre_roll.clear()
                        active_streak = 0
                        if switched and first_sid and first_sid != "0":
                            # Wait briefly for Xiaomi Intercom to finish caching the first utterance,
                            # but break immediately if user already started a new press in the target group.
                            clip_deadline = time.monotonic() + 1.2
                            while not stopping.is_set() and time.monotonic() < clip_deadline:
                                drain_raw_frames(stream, raw_pending, timeout=0.04)
                                if monitor.is_clip_ready(first_sid) or monitor.has_new_press_since(first_sid, current_group):
                                    break
                            if monitor.is_clip_ready(first_sid) and not stopping.is_set():
                                try:
                                    raw_amr = _read_lab_clip(first_sid)
                                    if len(raw_amr) > 8:
                                        pcm = decode_clip(raw_amr)
                                        if pcm and not stopping.is_set():
                                            print("正在补播切群首条语音", flush=True)
                                            if bridge:
                                                bridge.begin(current_group, (target_group, first_sid, switch_started_at))
                                            dictate(pcm, time.monotonic(), stopping, bridge=bridge)
                                except (OSError, ValueError, subprocess.SubprocessError):
                                    print("切群首条语音补播失败 · 后续语音将实时上屏", flush=True)
                            elif not stopping.is_set() and not monitor.has_new_press_since(first_sid, current_group):
                                # User is still holding PTT live across the group switch; preserve
                                # first_sid so audio-frame trigger can still arm voice reply.
                                pending_switch_press = (target_group, first_sid, switch_started_at)
                        monitor.mark_switch_succeeded()
                        continue
                    monitor.set_active_group(current_group)
                    print(f"检测到「{target_group}」群信号，但未能完成切群（再按一次即可重试）", flush=True)
                frames = drain_raw_frames(stream, raw_pending, timeout=0.05)
                triggered_reason = None
                triggered_by_event = False
                press_event = monitor.pop_same_group_press(current_group)
                if press_event is not None:
                    press_group, _, press_ts = press_event
                    has_voiced_preroll = any(r >= VOICE_RMS_THRESHOLD for _, _, r in pre_roll)
                    if not (monitor.stopped_since(press_ts, current_group) and not has_voiced_preroll):
                        triggered_reason = f"收到小米对讲机按键事件（{press_group}）· 提前唤起豆包"
                        triggered_by_event = True

                for raw in frames:
                    if stopping.is_set():
                        break
                    mono, pcm, rms = s16_stereo_to_f32_mono(raw)
                    pre_roll.append((mono, pcm, rms))
                    if triggered_reason is not None:
                        continue
                    if rms >= VOICE_RMS_THRESHOLD:
                        if PTTChime.is_tone_frame(mono, rms) and monitor.pop_same_group_press(current_group) is None:
                            # Avoid arming on a stray release chime when no MEMBER_STARTED event occurred.
                            active_streak = 0
                            continue
                        active_streak += 1
                    else:
                        active_streak = 0
                    if active_streak >= MIN_TRIGGER_FRAMES:
                        triggered_reason = f"Android 首个有效音频帧（RMS={rms:.4f}）· 正在触发豆包免按"

                if triggered_reason is None or stopping.is_set():
                    continue

                if bridge:
                    effective_press = press_event if triggered_by_event else None
                    if effective_press is None and pending_switch_press is not None:
                        if pending_switch_press[0] == current_group:
                            effective_press = pending_switch_press
                    pending_switch_press = None
                    bridge.begin(current_group, effective_press)
                else:
                    pending_switch_press = None
                first_audio_at = time.monotonic()
                print(triggered_reason, flush=True)
                print("PTT_HANDSFREE_BEGIN", flush=True)

                queued = deque(pre_roll)
                pre_roll.clear()
                active_streak = 0

                if not wait_for_app_draining(stream, raw_pending, stopping, 10.0, capture_frames=queued):
                    print("输入框或豆包未就绪 · 已跳过本段", flush=True)
                    cooldown_until = time.monotonic() + 1.5
                    while not stopping.is_set() and time.monotonic() < cooldown_until:
                        drain_raw_frames(stream, raw_pending, timeout=0.05)
                    pre_roll.clear()
                    active_streak = 0
                    continue

                # Give Doubao a short window to open Telemic while continuing to buffer live frames.
                # After >= 5 minutes of idle (or first turn), allow extra cold-start lead time so
                # Doubao does not clip the opening syllables (e.g. voice reply trigger phrases).
                is_cold = (time.monotonic() - last_dictation_at) >= DOUBAO_COLD_IDLE_SECONDS
                arm_lead = DOUBAO_EVENT_LEAD_SECONDS if triggered_by_event else DOUBAO_ARM_LEAD_SECONDS
                if is_cold:
                    arm_lead = max(arm_lead, DOUBAO_COLD_ARM_LEAD_SECONDS)
                lead_until = time.monotonic() + arm_lead
                while not stopping.is_set() and time.monotonic() < lead_until:
                    for extra in drain_raw_frames(stream, raw_pending, timeout=0.02):
                        emono, epcm, erms = s16_stereo_to_f32_mono(extra)
                        queued.append((emono, epcm, erms))

                if stopping.is_set():
                    break

                last_dictation_at = time.monotonic()
                print(f"开始实时送入 Telemic · 首帧后 {time.monotonic() - first_audio_at:.2f} 秒", flush=True)
                pcm_queue = bytearray()
                voiced_frames = 0
                stripped = strip_leading_chime_frames(queued)
                # Ensure >= 160 ms of quiet lead-in before the first voiced frame so Doubao
                # never clips the opening syllable of a short standalone command like "完毕".
                leading_quiet = 0
                for _, _, frms in stripped:
                    if frms >= VOICE_RMS_THRESHOLD:
                        break
                    leading_quiet += 1
                if stripped and leading_quiet < 8:
                    pcm_queue.extend(bytes((8 - leading_quiet) * FRAME_SAMPLES * 4))
                for _, fpcm, frms in stripped:
                    pcm_queue.extend(fpcm)
                    if frms >= VOICE_RMS_THRESHOLD:
                        voiced_frames += 1

                next_send_at = time.monotonic()
                quiet_frames = 0
                total_frames = 0
                ended_early = False
                draining_reason = None
                chime = PTTChime()

                try:
                    while not stopping.is_set() and total_frames < max_frames_limit:
                        if app_message(0) == "END":
                            ended_early = True
                            break
                        if draining_reason is None and total_frames > PTT_RELEASE_GUARD_FRAMES:
                            if monitor.stopped_since(first_audio_at + 0.25, current_group):
                                draining_reason = "released"
                                print(f"收到小米对讲机松手事件（有效语音 {voiced_frames * 0.02:.2f} 秒）· 正在结束豆包免按", flush=True)
                        for live_raw in drain_raw_frames(stream, raw_pending, timeout=0.005):
                            lmono, lpcm, lrms = s16_stereo_to_f32_mono(live_raw)
                            total_frames += 1
                            if draining_reason is not None:
                                continue
                            tone, tone_frames = chime.observe(
                                lmono, lrms, check_press=False,
                                check_release=total_frames > PTT_RELEASE_GUARD_FRAMES,
                            )
                            if tone == "release":
                                trim_bytes = min(len(pcm_queue), max(0, tone_frames - 1) * FRAME_SAMPLES * 4)
                                if trim_bytes:
                                    del pcm_queue[-trim_bytes:]
                                draining_reason = "released"
                                print(f"识别到 PTT 松开滴声（有效语音 {voiced_frames * 0.02:.2f} 秒）· 正在结束豆包免按", flush=True)
                                continue
                            if lrms >= VOICE_RMS_THRESHOLD:
                                quiet_frames = 0
                                voiced_frames += 1
                                pcm_queue.extend(lpcm)
                            else:
                                quiet_frames += 1
                                held_limit = max(silence_frames_limit, int(PTT_HELD_SILENCE_SECONDS * 50)) if triggered_by_event else silence_frames_limit
                                limit = held_limit if voiced_frames > 0 else pre_speech_frames_limit
                                if quiet_frames >= limit:
                                    draining_reason = "idle"
                                    wait_sec = (limit / 50.0) if voiced_frames > 0 else PRE_SPEECH_IDLE_SECONDS
                                    print(f"检测到连续静音 {wait_sec:.1f} 秒（有效语音 {voiced_frames * 0.02:.2f} 秒）· 正在结束豆包免按", flush=True)
                                else:
                                    pcm_queue.extend(lpcm)

                        while len(pcm_queue) >= TELEMIC_PACKET_BYTES:
                            now = time.monotonic()
                            if now < next_send_at:
                                break
                            packet = bytes(pcm_queue[:TELEMIC_PACKET_BYTES])
                            del pcm_queue[:TELEMIC_PACKET_BYTES]
                            udp.send(PCM_HEADER + packet)
                            rate = CATCHUP_SPEED if len(pcm_queue) > CATCHUP_THRESHOLD_BYTES else 1.0
                            step = (len(packet) / PCM_BYTES_PER_SECOND) / rate
                            next_send_at = max(now, next_send_at + step)

                        if draining_reason is not None and len(pcm_queue) < TELEMIC_PACKET_BYTES:
                            break

                    # Flush a brief quiet tail directly into Telemic so Doubao finalizes
                    # trailing syllables on short standalone commands ("完毕") before hotkey stop.
                    if not stopping.is_set() and not ended_early and voiced_frames > 0:
                        tail_packets = 22 if draining_reason == "released" else 25
                        silent_packet = PCM_HEADER + bytes(TELEMIC_PACKET_BYTES)
                        tail_next = max(time.monotonic(), next_send_at)
                        for _ in range(tail_packets):
                            if stopping.is_set():
                                break
                            wait = tail_next - time.monotonic()
                            if wait > 0:
                                drain_raw_frames(stream, raw_pending, timeout=min(wait, 0.01))
                            udp.send(silent_packet)
                            tail_next += TELEMIC_PACKET_BYTES / PCM_BYTES_PER_SECOND
                finally:
                    if not stopping.is_set():
                        print(dictation_end_event(voiced_frames), flush=True)

                if not stopping.is_set():
                    if not wait_for_app_draining(stream, raw_pending, stopping, 18.0, bridge=bridge):
                        print("豆包未确认写入 · 监听继续", flush=True)
                    else:
                        print("Android 35 实时取音已待命 · 等待下一段群语音", flush=True)
                    # Self-heal Xiaomi Intercom "ghost in-group" (UI shows group, but server
                    # session dropped to ingroup=0 so PTT signaling arrives with 0.00s audio).
                    if voiced_frames > 0:
                        zero_voice_event_streak = 0
                    elif triggered_by_event and current_group and (time.monotonic() - first_audio_at) >= 1.5:
                        zero_voice_event_streak += 1
                        if zero_voice_event_streak >= 2 and (time.monotonic() - last_rejoin_at) >= 60.0:
                            zero_voice_event_streak = 0
                            last_rejoin_at = time.monotonic()
                            alt_candidates = [g for g in ("codex", "Antigravity", "muse")
                                              if g.lower() != current_group.lower()]
                            if alt_candidates:
                                alt_group = alt_candidates[0]
                                print(
                                    f"连续 2 次收到「{current_group}」按键事件但无有效语音（疑似对讲机假在线）· 后台自动重进群恢复",
                                    flush=True,
                                )
                                invalidate_group_tap_cache()
                                if switch_lab_group(alt_group, known_in_group=True, skip_confirm=True, use_cache=False):
                                    time.sleep(0.45)
                                switch_lab_group(current_group, known_in_group=True, skip_confirm=True, use_cache=False)
                                monitor.set_active_group(current_group)
                                monitor.mark_switch_succeeded()
                                print(f"已自动重进「{current_group}」群并恢复语音通道", flush=True)
                    # Give Doubao ~250ms to finish dismissing its hands-free overlay before
                    # re-arming, while preserving incoming audio in pre_roll so no words drop.
                    rearm_until = time.monotonic() + DOUBAO_REARM_COOLDOWN_SECONDS
                    while not stopping.is_set() and time.monotonic() < rearm_until:
                        for extra in drain_raw_frames(stream, raw_pending, timeout=0.02):
                            pre_roll.append(s16_stereo_to_f32_mono(extra))
    finally:
        if bridge:
            bridge.close()
        monitor.close()


def run_android_live(stopping, idle_seconds=SILENCE_END_SECONDS):
    from ptt_doubao import DoubaoTranscriber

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

    silence_frames_limit = max(1, int(idle_seconds * 50))
    pre_speech_frames_limit = max(silence_frames_limit, int(PRE_SPEECH_IDLE_SECONDS * 50))
    max_frames_limit = int(MAX_UTTERANCE_SECONDS * 50)
    failures = 0
    offline_since = None
    offline_failures = 0
    last_offline_notice = 0.0
    last_offline_state = None

    while not stopping.is_set():
        state = emulator_adb_state()
        if state != "device":
            now = time.monotonic()
            if offline_since is None or state != last_offline_state:
                if offline_since is None:
                    offline_since = now
                last_offline_state = state
                last_offline_notice = now
                err = EmulatorUnavailableError(state)
                print(
                    f"Android 35 {err} · 暂停重连刷屏，每 {OFFLINE_BACKOFF_SECONDS[-1]:.0f} 秒静默检测恢复（请重新启动模拟器）",
                    flush=True,
                )
            elif now - last_offline_notice >= OFFLINE_REMINDER_SECONDS:
                mins = max(1, int((now - offline_since) // 60))
                last_offline_notice = now
                print(f"仍在等待 Android 35 模拟器（{LAB_SERIAL}）恢复（已离线 {mins} 分钟）", flush=True)
            delay = OFFLINE_BACKOFF_SECONDS[min(offline_failures, len(OFFLINE_BACKOFF_SECONDS) - 1)]
            offline_failures += 1
            if stopping.wait(delay):
                break
            continue

        if offline_since is not None:
            print(f"检测到 Android 35 模拟器（{LAB_SERIAL}）已上线 · 正在恢复实时音频流", flush=True)
            offline_since = None
            offline_failures = 0
            last_offline_notice = 0.0
            last_offline_state = None
            failures = 0

        started_at = time.monotonic()
        try:
            _stream_session(stopping, idle_seconds, silence_frames_limit, pre_speech_frames_limit, max_frames_limit)
            failures = 0
        except BrokenPipeError:
            raise
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if stopping.is_set():
                break
            now = time.monotonic()
            post_state = emulator_adb_state()
            if post_state != "device":
                offline_since = now
                last_offline_state = post_state
                last_offline_notice = now
                offline_failures = 1
                err = EmulatorUnavailableError(post_state)
                print(
                    f"Android 35 实时音频流断开（{err}）· 暂停重连刷屏，每 {OFFLINE_BACKOFF_SECONDS[-1]:.0f} 秒静默检测恢复（请重新启动模拟器）",
                    flush=True,
                )
                if stopping.wait(OFFLINE_BACKOFF_SECONDS[0]):
                    break
                continue
            if now - started_at >= 15.0:
                failures = 0
            delay = RECONNECT_BACKOFF_SECONDS[min(failures, len(RECONNECT_BACKOFF_SECONDS) - 1)]
            failures += 1
            print(f"Android 35 实时音频流断开（{_format_stream_error(exc)}）· {delay:.0f} 秒后自动重连", flush=True)
            if stopping.wait(delay):
                break

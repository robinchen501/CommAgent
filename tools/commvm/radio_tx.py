"""Single-shot CommVM transport. No retries, no host audio output."""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from enum import Enum
import hashlib
import os
import re
import subprocess
import sys
import time
import threading
import xml.etree.ElementTree as ET
from typing import Callable


class TxStage(Enum):
    SOURCE = '开麦前：复核本轮来源'
    PCM = '开麦前：语音格式检查'
    TRANSPORT = '开麦前：隔离设备与双向 TLS'
    TURN = '开麦前：检查原回传凭证'
    TARGET = '开麦前：检查群和对讲界面'
    PROBE = '开麦前：本地录音自检'
    BASELINE = '开麦前：检查群、音频隔离和本地缓存'
    BEFORE_PRESS = '开麦前：检查录音空闲'
    PRESS = '请求按下对讲键'
    RECORD = '按键后：等待录音'
    WARMUP = '按键后：录音预热'
    INJECT = '按键后：注入回复音频'


# Allowlist program-defined causes only. Never print tool output, user text,
# device identifiers, group/chat names, exception payloads, or file paths.
_TX_REASONS = {
    (RuntimeError, 'capture I/O failure'): '模拟器录音驱动断流',
    (RuntimeError, 'capture monitor unavailable'): '录音驱动监测中断',
    (RuntimeError, 'different turn'): '原回传凭证已失效',
    (RuntimeError, 'busy or cancelled'): '录音已占用或本轮已取消',
    (RuntimeError, 'recording not confirmed'): '未能持续确认录音',
    (RuntimeError, 'stopped'): '本轮来源已失效',
    (RuntimeError, 'previous capture not released'): '上一段录音未释放',
    (RuntimeError, 'probe unavailable'): '本地录音探针未就绪',
    (RuntimeError, 'probe failed'): '本地录音探针未通过',
    (RuntimeError, 'local floor unavailable'): '未能绑定本机 SDK 话权来源',
    (RuntimeError, 'local floor not confirmed'): '未确认本机获得当前流的独占话权',
    (ValueError, 'wrong AVD'): '不是隔离实验实例',
    (ValueError, 'media not muted'): '媒体未通过隔离核验',
    (ValueError, 'wrong activity'): '不在对讲页面',
    (ValueError, 'audio route changed'): '音频隔离状态变化',
    (ValueError, 'target changed'): '来源群、前台或按键位置变化',
    (ValueError, 'unexpected channel'): '当前群不是原来源群',
    (ValueError, 'PTT disabled'): '对讲键不可用',
    (ValueError, 'silent probe'): '本地录音探针静音',
    (ValueError, 'weak or mismatched probe'): '本地录音探针偏弱或不匹配',
    (ValueError, 'incomplete probe'): '本地录音探针不完整',
    (ValueError, 'unknown probe'): '本地录音探针校验失败',
    (ValueError, 'unexpected viewport'): '模拟器分辨率异常',
    (ValueError, 'short clip'): '本地录音时长不足',
}
_SOURCE_NOTES = {
    'same_group_new_press': '同群收到不同按键事件；不能确认是本机回显，已中止',
    'group_changed': '检测到切群，已中止',
    'local_floor_unproven': '本机话权凭证不完整、冲突或已结束，已中止',
}


def error_class(exc):
    name = type(exc).__name__
    return name if name in {'RuntimeError', 'ValueError', 'TimeoutError', 'TimeoutExpired',
                            'FutureTimeoutError', 'CalledProcessError', 'OSError',
                            'ConnectionError', 'FileNotFoundError', '_MultiThreadedRendezvous'} else '其他异常'


def error_detail(exc):
    if type(exc) in (RuntimeError, ValueError) and len(exc.args) == 1 and isinstance(exc.args[0], str):
        reason = _TX_REASONS.get((type(exc), exc.args[0]))
        if reason:
            return f'{error_class(exc)}({reason})'
        if 'not enough values to unpack' in exc.args[0] or 'too many values to unpack' in exc.args[0]:
            return f'{error_class(exc)}(对讲界面控件暂不可见)'
    return error_class(exc)


@dataclass
class TxTrace:
    source_loss: Callable[[], object]
    floor: object = None
    stage: TxStage = TxStage.SOURCE
    press_requested: bool = False
    press_ack: bool = False
    audio_requested: bool = False
    release_requested: bool = False
    release_ack: bool = False
    last_release_at: float = 0.0
    resume_offset: int = 0

    def failure(self, exc):
        reason = None
        # Type and exact tuple must match a known constant. Do not format the exception.
        if type(exc) in (RuntimeError, ValueError) and len(exc.args) == 1 and isinstance(exc.args[0], str):
            reason = _TX_REASONS.get((type(exc), exc.args[0]))
        parts = [self.stage.value]
        if reason:
            parts.append(reason)
        try:
            loss = self.source_loss()
        except Exception:
            loss = None  # A failed diagnostic cannot change the failure or trigger a retry.
        if isinstance(loss, str) and loss in _SOURCE_NOTES:
            parts.append(_SOURCE_NOTES[loss])
        if self.press_requested:
            parts.append('按键请求已应答' if self.press_ack else '按键请求已发出，未确认')
        else:
            parts.append('未请求按键')
        parts.append('已请求注入回复，接收未确认' if self.audio_requested else '未开始注入回复语音')
        if self.release_requested:
            parts.append('松键请求已应答' if self.release_ack else '已请求松键，未确认')
        parts.append(error_class(exc))
        try:
            code = exc.code().name
            if code in ('DEADLINE_EXCEEDED', 'UNAVAILABLE', 'CANCELLED', 'INTERNAL',
                        'RESOURCE_EXHAUSTED', 'UNKNOWN', 'UNAUTHENTICATED', 'INVALID_ARGUMENT'):
                parts.append('gRPC ' + code)
        except Exception:
            pass
        return ' · '.join(parts)


def button(xml, group, *, local_check=False):
    root = ET.fromstring(xml.split(b'</hierarchy>')[0]+b'</hierarchy>')
    def field(key):
        node, = [n for n in root.iter('node') if n.get('resource-id') ==
                 'com.ifengyu.intercom:id/'+key]
        return node
    if field('title').get('text') != group:
        raise ValueError('unexpected channel')
    b = field('ll_hold_on_to_speak')
    if not local_check and b.get('enabled') != 'true':
        raise ValueError('PTT disabled')
    left, top, right, bottom = map(int, re.findall(r'-?\d+', b.get('bounds', '')))
    if not (0 <= left < right <= 540 and 0 <= top < bottom <= 960):
        raise ValueError('unexpected viewport')
    return (left+right)//2, (top+bottom)//2


# AppOps can become active before the microphone actually consumes PCM.
# Keep live warmup short so injectAudio feeds silence promptly before AudioRecord starves,
# and rely on padded_audio()'s 500ms leading silence to cover startup.
CAPTURE_WARMUP = .30
LIVE_CAPTURE_WARMUP = .20
# Keep a passed local loopback probe valid across Dot tool calls + cloud TTS.
PREPARED_TTL = 45


def hold(touch, recording, inject, valid, timeout=2, *, trace=None, arm_floor=None, verify_floor=None):
    if trace:
        trace.stage = TxStage.BEFORE_PRESS
    if not valid() or recording() or not valid():
        raise RuntimeError('busy or cancelled')
    if arm_floor is not None:
        if not arm_floor():
            raise RuntimeError('local floor unavailable')
        if not valid():
            raise RuntimeError('stopped')
    try:
        if trace:
            trace.stage = TxStage.PRESS
            trace.press_requested = True
        touch(200)
        if trace:
            trace.press_ack = True
            trace.stage = TxStage.RECORD
        end = time.monotonic()+timeout
        while valid() and time.monotonic() < end:
            if recording():
                if trace:
                    trace.stage = TxStage.WARMUP
                ready = time.monotonic() + LIVE_CAPTURE_WARMUP
                if ready >= end:
                    break
                while time.monotonic() < ready:
                    if not valid():
                        raise RuntimeError('stopped')
                    time.sleep(.02)
                if valid() and recording() and valid() and time.monotonic() < end:
                    if verify_floor is not None:
                        if not verify_floor():
                            raise RuntimeError('local floor not confirmed')
                        if not valid() or not recording() or not valid() or time.monotonic() >= end:
                            raise RuntimeError('stopped')
                    if trace:
                        trace.stage = TxStage.INJECT
                        trace.audio_requested = True
                    started = getattr(valid, 'dot_started', None)
                    if isinstance(started, float):
                        print(f'Dot 开始注入 · 按键后 {time.monotonic()-started:.2f} 秒 · 非实体首音', flush=True)
                    inject()
                    return
                break
            time.sleep(.03)
        raise RuntimeError('recording not confirmed')
    finally:
        if trace:
            trace.release_requested = True
        touch(0)
        if trace:
            trace.release_ack = True
            trace.last_release_at = time.monotonic()


def isolated_music(dump):
    # In single-AVD mode scrcpy is the active sink. Muting the entire
    # stream here would silence incoming speech. Require speaker index zero.
    music = dump.split(b'- STREAM_MUSIC:', 1)
    if len(music) != 2:
        return False
    block = music[1].split(b'\n- STREAM_', 1)[0]
    if re.search(rb'(?m)^\s*Muted: true\s*$', block):
        return True
    return bool(re.search(rb'(?m)^\s*Devices: remote_submix\(8000\)\s*$', block)
                and re.search(rb'(?m)^\s*Current:.*?\b2 \(speaker\): 0(?:,|$)', block))


PROBE = '/data/local/tmp/commvm-local-probe-0849'
PROBE_SHA = b'3644b05359be6ee6556e0f14d942ca21a1b18968cf434aeddcc36cdfc6e37245'
REFERENCE_SHA = '5ad312029a30f0a52192ee8af68009338fa7ddcd377bd53e0be2b3a71ffbdf9b'


def verify_capture(reference, capture, report=None):
    if len(capture) != 8100 + 96000:
        raise ValueError('incomplete probe')
    return compare_audio(reference, capture[8100:], report, verify_tail=True)


def compare_audio(reference, audio, report=None, *, verify_tail=False):
    import numpy as np
    if len(audio) < len(reference):
        raise ValueError('short clip')
    def envelope(data):
        samples = np.frombuffer(data, '<i2').astype(float)
        return samples[:len(samples)//160*160].reshape(-1,160).std(axis=1)
    ref = envelope(reference)
    actual = envelope(audio)
    if report is not None:
        report['peak'] = int(np.abs(np.frombuffer(audio, '<i2').astype(int)).max())
    if actual.max() < 330 or ref.max() < 330:
        raise ValueError('silent probe')
    windows = np.lib.stride_tricks.sliding_window_view(actual, len(ref))
    centered = windows - windows.mean(axis=1, keepdims=True)
    r = ref - ref.mean()
    scores = np.sum(centered*r, axis=1) / np.maximum(1, np.linalg.norm(centered,axis=1)*np.linalg.norm(r))
    i = int(scores.argmax())
    aligned = windows[i]
    active = np.flatnonzero(ref > 300)
    head, end = int(active[0]), int(active[-1]) + 1
    gain = np.linalg.norm(aligned)/np.linalg.norm(ref)
    head_ratio = np.linalg.norm(aligned[head:head+10]) / max(1, gain*np.linalg.norm(ref[head:head+10]))
    tail = slice(max(0, end-10), end)
    tail_ratio = np.linalg.norm(aligned[tail]) / max(1, gain*np.linalg.norm(ref[tail]))
    if report is not None:
        report.update(correlation=float(scores[i]), head_ratio=float(head_ratio),
                      tail_ratio=float(tail_ratio), gain=float(gain))
    if (not np.isfinite(scores[i]) or scores[i] < .85 or gain < .1 or
            head_ratio < .7 or (verify_tail and tail_ratio < .7)):
        raise ValueError('weak or mismatched probe')
    return float(scores[i])


def capture_released(dump):
    # The emulator retains historical 8 kHz inputs. Only live input threads
    # count; the 48 kHz scrcpy output monitor must be allowed to keep running.
    live = dump.split(b'Historical Thread Log', 1)[0]
    if not re.search(rb'(?m)^Output thread ', live):
        return False
    for block in re.split(rb'(?m)^Input thread ', live)[1:]:
        rate = re.search(rb'(?m)^\s+Sample rate: (\d+) Hz', block)
        if not rate or rate[1] == b'8000':
            return False
    return True


def wait_capture_release(adb, valid):
    deadline = time.monotonic() + 2
    while valid() and time.monotonic() < deadline:
        dump = adb('shell', "dumpsys media.audio_flinger | grep -E '^(Output thread |Input thread |  Sample rate: |Historical Thread Log)'")
        if capture_released(dump):
            return
        time.sleep(.15)
    raise RuntimeError('previous capture not released')


def preflight(profile, command, adb, send, valid, report=None):
    reference = (profile.resolve().parent/'test-minus3.pcm').read_bytes()
    if (hashlib.sha256(reference).hexdigest() != REFERENCE_SHA or
            adb('shell','sha256sum',PROBE).split()[0] != PROBE_SHA):
        raise ValueError('unknown probe')
    wait_capture_release(adb, valid)
    if not valid():
        raise RuntimeError('busy')
    # stdin belongs to the App control pipe. adb shell -T still forwards
    # input and can consume OK:<client>:<digest> while the early probe is running.
    with subprocess.Popen(command+['shell','-T',PROBE], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        try:
            time.sleep(CAPTURE_WARMUP)
            if proc.poll() is not None or not valid():
                raise RuntimeError('probe unavailable')
            send(reference, local_capture=True)
            raw, err = proc.communicate(timeout=3)
            if proc.returncode or b'xruns=0' not in err.splitlines() or not valid():
                raise RuntimeError('probe failed')
            return verify_capture(reference, raw, report)
        finally:
            if proc.poll() is None:
                proc.kill()


@contextmanager
def controller(rt):
    import grpc
    sys.path.insert(0, str(rt/'grpc_gen'))
    try:
        import emulator_controller_pb2 as pb
        import emulator_controller_pb2_grpc as rpc
    finally:
        sys.path.pop(0)
    profile = rt/'voice-lab/tx-profile'
    cert = (profile/'cert').read_bytes()
    creds = grpc.ssl_channel_credentials(cert, (profile/'key').read_bytes(), cert)
    with grpc.secure_channel('127.0.0.1:8568', creds, options=[('grpc.enable_retries',0)]) as ch:
        grpc.channel_ready_future(ch).result(timeout=3)
        stub = rpc.EmulatorControllerStub(ch)
        yield stub, pb


def compensate_pcm(pcm, ppm=0):
    """Precompensate 8 kHz S16LE input PCM for measured linear clock drift only.

    Uses a 16-tap Blackman-windowed sinc resampler instead of linear interpolation
    to avoid periodic high-frequency amplitude modulation (tremolo) at the drift beat rate.
    """
    if isinstance(ppm, bool) or not isinstance(ppm, int) or abs(ppm) > 10000:
        raise ValueError('expected signed clock error within one percent')
    if not ppm or not pcm:
        return pcm
    if len(pcm) % 2:
        raise ValueError('invalid PCM')
    import numpy as np
    samples = np.frombuffer(pcm, '<i2').astype(np.float64)
    n_in = len(samples)
    if n_in < 2:
        return pcm
    scale = 1.0 + ppm / 1e6
    n_out = round(n_in / scale)
    if n_out <= 0:
        return b''
    half_taps = 8
    offsets = np.arange(-half_taps + 1, half_taps + 1, dtype=np.int64)
    out = np.empty(n_out, dtype=np.int16)
    block = 16384
    for start in range(0, n_out, block):
        end = min(start + block, n_out)
        pos = np.arange(start, end, dtype=np.float64) * scale
        base = np.floor(pos).astype(np.int64)
        frac = pos - base
        idx = np.clip(base[:, None] + offsets[None, :], 0, n_in - 1)
        d = frac[:, None] - offsets[None, :]
        win = 0.42 + 0.5 * np.cos(np.pi * d / half_taps) + 0.08 * np.cos(2.0 * np.pi * d / half_taps)
        w = np.sinc(d) * win
        w /= np.sum(w, axis=1, keepdims=True)
        y = np.sum(samples[idx] * w, axis=1)
        out[start:end] = np.clip(np.rint(y), -32768, 32767).astype(np.int16)
    return out.astype('<i2', copy=False).tobytes()


DEFAULT_INPUT_PPM = 5568


def _configured_input_ppm():
    raw = os.environ.get('COMMVM_INPUT_PPM', '').strip()
    if not raw:
        return DEFAULT_INPUT_PPM
    try:
        ppm = int(raw)
    except ValueError:
        return 0
    return ppm if abs(ppm) <= 10000 else 0


def padded_audio(pcm, *, local_capture=False, continuation=False):
    # The fixed 6 s probe already has ~380/830 ms of silence in its 4.51 s
    # reference. Reserve margin for capture warmup, state checks and gRPC drain.
    # First live chunk uses 800ms lead-in (+200ms from _normalize_pcm) so radio
    # squelch opens cleanly; continuation chunks use a tighter 450ms lead-in
    # (+200ms from _normalize_pcm = 650ms) and 300ms tail (+200ms = 500ms) for
    # crisp transitions without clipping opening or ending syllables.
    if local_capture:
        before, after = (6400, 3200)
    elif continuation:
        before, after = (4800, 2400)
    else:
        before, after = (12800, 4800)
    data = bytes(before)+pcm+bytes(after)
    return data + bytes(-len(data)%320)


def watch_capture_errors(lines, failed, clock=time.monotonic):
    # -T 1 can return a stale line. Require a sustained fault during this stream.
    recent = []
    for line in lines:
        # A closed capture handle no longer emits read errors. Include failed
        # reopens, but never count speaker or other sample-rate failures.
        read_error = b"pcm_readi failed" in line and b"I/O error" in line
        reopen_error = (
            b" sampleRateHz=8000 " in line and b" isOut=0" in line
            and any(msg in line for msg in (
                b"pcm_open failed for ", b"pcm_open returned nullptr for ",
                b"pcm_prepare failed for "))
        )
        if not (read_error or reopen_error):
            continue
        now = clock()
        recent = [t for t in recent if now - t <= .8]
        recent.append(now)
        if len(recent) >= 4:
            failed.set()
            return


@contextmanager
def capture_guard(command, valid):
    failed = threading.Event()
    with subprocess.Popen(command + ['logcat', '-T', '1', '-v', 'raw',
                                     'android.hardware.audio@7.1-impl.ranchu:W', '*:S'],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        reader = threading.Thread(target=watch_capture_errors,
                                  args=(proc.stdout, failed), daemon=True)
        reader.start()
        def healthy():
            if failed.is_set():
                print('CommVM 录音驱动连续读取失败 · 停止本次注入', flush=True)
                raise RuntimeError('capture I/O failure')
            if proc.poll() is not None:
                raise RuntimeError('capture monitor unavailable')
            return valid()
        try:
            yield healthy
        finally:
            proc.kill()
            proc.wait()
            reader.join(timeout=1)


@contextmanager
def transport(rt, valid, connection=None, *, probe_sender=None):
    lab = rt/'voice-lab'
    # Bind the exact isolated instance, never auto-pick the first connected device.
    profile = lab/'tx-profile'
    command = [str(lab/'api35/sdk/platform-tools/adb'), '-P','5059','-s','emulator-5588']
    def adb(*args):
        return subprocess.check_output(command+list(args), timeout=4,
                                       stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if adb('emu','avd','name').splitlines()[0] != b'CommVM':
        raise ValueError('wrong AVD')
    if not isolated_music(adb('shell','dumpsys audio')):
        raise ValueError('media not muted')
    # Start logcat before opening any recording. Never fork during audio startup.
    channel = controller(rt) if connection is None else nullcontext(connection)
    with channel as (stub, pb), capture_guard(command, valid) as healthy:
        def inject(pcm, *, local_capture=False, continuation=False):
            if probe_sender is not None:
                if not local_capture or continuation:
                    raise ValueError('local probe only')
                return probe_sender(stub, pb, pcm, healthy)
            if not local_capture:
                ppm = _configured_input_ppm()
                if ppm:
                    pcm = compensate_pcm(pcm, ppm)
            data = padded_audio(pcm, local_capture=local_capture, continuation=continuation)
            fmt = pb.AudioFormat(samplingRate=8000,channels=0,format=1)
            stream_packets(stub.injectAudio, data,
                           lambda chunk: pb.AudioPacket(format=fmt,audio=chunk), healthy)
        def idle():
            if not valid():
                return False
            state = adb('shell','cmd appops get com.ifengyu.intercom RECORD_AUDIO')
            return b'RECORD_AUDIO: allow' in state and b'running' not in state
        yield profile, command, adb, inject, idle, stub, pb


def prepare_turn(rt, group, valid):
    # A capture guard latches faults. Close the entire local probe transport
    # before retrying, and recheck the UI and group on the fresh connection.
    for attempt in range(2):
        try:
            return _prepare_once(rt, group, valid)
        except RuntimeError as exc:
            if attempt or str(exc) != 'capture I/O failure' or not valid():
                raise
            print('本地录音断流 · 释放连接并重新自检一次', flush=True)
            time.sleep(3.0)
            if not valid():
                raise RuntimeError('cancelled')


def _prepare_once(rt, group, valid):
    """Check local capture during reception. The send button may still be disabled."""
    with transport(rt, valid) as (profile, command, adb, inject, idle, _, _):
        xy = None
        for attempt in range(3):
            if not valid():
                raise RuntimeError('cancelled')
            try:
                xy = button(adb('exec-out','uiautomator','dump','/dev/tty'), group, local_check=True)
                break
            except (ET.ParseError, ValueError) as exc:
                # Incoming-speech UI animation can briefly make uiautomator dump incomplete.
                if (attempt < 2 and type(exc) is ET.ParseError) or (
                        attempt < 2 and isinstance(exc, ValueError)
                        and exc.args and isinstance(exc.args[0], str)
                        and 'unpack' in exc.args[0]):
                    time.sleep(0.4)
                    continue
                raise
        if not valid():
            raise RuntimeError('cancelled')
        for attempt in range(2):
            report = {}
            try:
                preflight(profile, command, adb, inject, idle, report=report)
                break
            except (RuntimeError, ValueError) as exc:
                if (attempt == 0 and str(exc) in ('weak or mismatched probe', 'silent probe')
                        and valid()):
                    print(
                        f"本地自检波动（corr={report.get('correlation', 0):.2f} "
                        f"head={report.get('head_ratio', 0):.2f} tail={report.get('tail_ratio', 0):.2f}）· 重测一次",
                        flush=True,
                    )
                    time.sleep(1.0)
                    continue
                raise
        return (rt, group, valid, xy, time.monotonic())


def transmit(rt, group, pcm, valid, *, prepared=None, trace=None, verify_clip=True, continuation=False, connection=None):
    if trace:
        trace.stage = TxStage.PCM
    if not 1600 <= len(pcm) <= 55*16000 or len(pcm)%2:
        raise ValueError('invalid PCM')
    if trace:
        trace.stage = TxStage.TRANSPORT
    channel_scope = transport(rt, valid) if connection is None else transport(rt, valid, connection)
    with channel_scope as (profile, command, adb, inject, idle, stub, pb):
        if trace:
            trace.stage = TxStage.TURN
        if prepared is not None:
            root, channel, owner, (x,y), finished = prepared
            if root != rt or channel != group or owner is not valid or not valid():
                raise RuntimeError('different turn')
            if not 0 <= time.monotonic()-finished <= PREPARED_TTL:
                prepared = None
        if trace:
            trace.stage = TxStage.TARGET
        def touch(pressure):
            stub.sendTouch(pb.TouchEvent(touches=[pb.Touch(x=x,y=y,identifier=0,
                           pressure=pressure)]),timeout=2)
        def recording():
            state = adb('shell','cmd appops get com.ifengyu.intercom RECORD_AUDIO')
            return any(b'RECORD_AUDIO: allow' in line and b'running' in line
                       for line in state.splitlines())
        if prepared is None:
            x,y = button(adb('exec-out','uiautomator','dump','/dev/tty'), group)
            if b'com.ifengyu.intercom.ui.talk.TalkActivity' not in adb('shell','dumpsys window | grep mCurrentFocus'):
                raise ValueError('wrong activity')
            if not isolated_music(adb('shell','dumpsys audio')):
                raise ValueError('audio route changed')
            try:
                if trace:
                    trace.stage = TxStage.PROBE
                preflight(profile, command, adb, inject, idle)
            except Exception as exc:
                reason = {'silent probe': '录音静音', 'weak or mismatched probe': '录音偏弱或不匹配',
                          'unknown probe': '探针校验失败', 'incomplete probe': '录音不完整'}
                print('回传自检未通过 · 未按对讲键 · '+reason.get(str(exc), type(exc).__name__), flush=True)
                raise
        if trace:
            trace.stage = TxStage.BASELINE
        if ((prepared is None and button(adb('exec-out','uiautomator','dump','/dev/tty'), group) != (x,y))
                or not isolated_music(adb('shell','dumpsys audio'))
                or b'com.ifengyu.intercom.ui.talk.TalkActivity' not in adb('shell','dumpsys window | grep mCurrentFocus')):
            raise ValueError('target changed')
        wait_capture_release(adb, valid)
        before = cache_files(adb)
        floor = trace.floor if trace else None
        clip_result = None
        try:
            if floor is not None:
                hold(touch, recording, lambda: inject(pcm, continuation=continuation), valid, trace=trace,
                     arm_floor=lambda: floor.arm(adb), verify_floor=lambda: floor.ready(adb))
            elif trace:
                hold(touch, recording, lambda: inject(pcm, continuation=continuation), valid, trace=trace)
            else:
                hold(touch, recording, lambda: inject(pcm, continuation=continuation), valid)
        finally:
            if floor is not None:
                floor.close()
            if verify_clip and valid() and (floor is None or trace.audio_requested):
                try:
                    raw = new_clip(adb, before)
                    result = check_clip(rt, pcm, raw, trace=trace)
                except Exception:
                    result = '缓存无法确认'
                clip_result = result
                print('CommVM 回传 · '+result+' · 未验证实体接收', flush=True)
        return clip_result


CACHE = '/sdcard/Android/data/com.ifengyu.intercom/cache/speech'


def cache_files(adb):
    return set(adb('shell', 'ls', '-1', CACHE).splitlines())


def new_clip(adb, before):
    for _ in range(7):
        time.sleep(.15)
        added = cache_files(adb) - before
        if added:
            break
    name, = added
    if not re.fullmatch(rb'[0-9]+', name):
        raise ValueError('unexpected cache name')
    def read():
        return adb('exec-out', 'cat', CACHE+'/'+name.decode('ascii'))
    raw = read()
    time.sleep(.20)
    if not raw or raw != read() or cache_files(adb)-before != added:
        raise ValueError('unstable cache')
    return raw


def verified_tail_offset(pcm, audio, *, report=None):
    """Match the last voiced window to the source, then rewind at most 2s."""
    import numpy as np
    def frames(data):
        return np.frombuffer(data, '<i2', count=len(data)//320*160).reshape(-1,160).astype(float)
    src, rec = frames(pcm), frames(audio)
    if len(src) < 250 or len(rec) < 150 or len(rec) >= len(src):
        return 0
    live = np.flatnonzero(np.abs(rec).max(axis=1) >= 160)
    if not len(live):
        return 0
    end = int(live[-1])+1
    if end < 150 or len(rec)-end > 75:
        return 0
    window = rec[end-100:end].std(axis=1)
    if window.std() < 50:
        return 0
    # Search 5 ms phases because AMR delay need not align to a 20 ms frame.
    samples = src.ravel()
    ref = np.lib.stride_tricks.sliding_window_view(samples, 160)[::40].std(axis=1)
    windows = np.lib.stride_tricks.sliding_window_view(ref, 397)[:, ::4]
    centered = windows - windows.mean(axis=1, keepdims=True)
    w = window - window.mean()
    scores = (centered*w).sum(axis=1)/np.maximum(1, np.linalg.norm(centered,axis=1)*np.linalg.norm(w))
    pos = int(scores.argmax())
    if scores[pos] < .85 or np.any((scores >= scores[pos]-.05) & (np.abs(np.arange(len(scores))-pos)>12)):
        return 0
    cut = (pos+3)//4+100
    if not 0 <= end-cut <= 100 or len(src)-cut < 25 or cut < len(src)//2:
        return 0
    if report is not None:
        report['matched'] = True
    # First prefer true silence. Compressed voices may retain low-level noise
    # between syllables: allow a 40 ms valley only below both absolute and
    # relative energy ceilings, with a separate transient peak limit.
    peaks = np.abs(src).max(axis=1)
    for i in range(cut-3, cut-101, -1):
        if i >= 100 and (peaks[i-3:i+3] < 48).all():
            return i*320
    rms = np.sqrt(np.mean(src**2, axis=1))
    ceiling = min(128., np.percentile(rms[cut-100:cut], 90)*.075)
    start = max(100, cut-100)*160
    quiet = np.lib.stride_tricks.sliding_window_view(samples[start:(cut-1)*160], 320)[::40]
    levels = np.sqrt(np.mean(quiet**2, axis=1))
    safe = np.flatnonzero((levels < ceiling) & (np.abs(quiet).max(axis=1) < 512))
    if not safe.size:
        return 0
    best = int(safe[levels[safe].argmin()])
    return (start + best*40 + 160)*2


def check_clip(rt, pcm, raw, *, trace=None):
    import tempfile
    import wave
    from pathlib import Path
    import numpy as np
    with tempfile.TemporaryDirectory() as folder:
        src, dst = Path(folder)/'clip.amr', Path(folder)/'clip.wav'
        header = b'#!AMR\n'
        src.write_bytes(raw if raw.startswith(header) else header+raw)
        subprocess.run([sys.executable, '-B', rt.parent/'evidence-stage1/decode_opencore.py',
                        rt/'lib/libopencore-amrnb.0.dylib', src, dst],
                       check=True, timeout=4, capture_output=True)
        with wave.open(str(dst)) as f:
            audio = f.readframes(f.getnframes())
    if not audio:
        raise ValueError('empty clip')
    if np.abs(np.frombuffer(audio, '<i2').astype(int)).max() < 330:
        return '小米录音近静音'
    if trace is not None and trace.release_ack and len(audio) < len(pcm):
        alignment = {}
        trace.resume_offset = verified_tail_offset(pcm, audio, report=alignment)
        if not trace.resume_offset:
            why = '两秒内没有安全停顿' if alignment else '回录断点未能唯一匹配'
            print('尾部续读跳过 · '+why, flush=True)
    samples = np.frombuffer(audio, '<i2').astype(int)
    frames = np.abs(samples[:len(samples)//160*160].reshape(-1, 160)).max(axis=1)
    active = np.flatnonzero(frames >= 160)
    max_gap_ms = 0
    if len(active) > 1:
        silent_frames = frames[active[0]:active[-1]+1] < 100
        run = best = 0
        for flag in silent_frames:
            run = run + 1 if flag else 0
            if run > best:
                best = run
        max_gap_ms = best * 20
    span_note = f'，有声 {active[0]*0.02:.2f}-{active[-1]*0.02:.2f}s' if len(active) > 1 else ''
    dur_note = f'，录 {len(audio)/16000:.2f}s/原 {len(pcm)/16000:.2f}s{span_note}'
    gap_note = f'，内部最长静音 {max_gap_ms/1000:.2f}s' if max_gap_ms >= 100 else ''
    try:
        report = {}
        score = compare_audio(pcm, audio, report)
    except ValueError:
        corr = report.get('correlation')
        if (corr is not None and corr >= .85 and report.get('gain', 0) >= .1
                and report.get('head_ratio', 1) < .7):
            return f"小米录音匹配原句，但句首偏弱（相对增益 {report['head_ratio']:.2f}{dur_note}{gap_note}）"
        if corr is not None:
            ht = f"，首 {report.get('head_ratio', 0):.2f}/尾 {report.get('tail_ratio', 0):.2f}/增益 {report.get('gain', 0):.2f}"
            return f"小米录音与原句匹配不足（相关系数 {corr:.3f}{ht}{dur_note}{gap_note}）"
        return f'小米录音与原句匹配不足{dur_note}{gap_note}'
    return f'小米录音匹配原句（相关系数 {score:.3f}{dur_note}{gap_note}）'


def needs_chunk_retry(clip_result):
    """Return True only when Xiaomi capture shows a clear silent or mid-stream cutoff.

    On 20-50s continuous clips, tiny ~0.3-0.5% virtual-clock stretch lowers global rigid
    Pearson correlation to ~0.55-0.65 even when speech is 100% intact (head/tail >= 1.0,
    voiced span ~95% of source). Never repeat a healthy long clip on correlation alone.
    """
    if not isinstance(clip_result, str):
        return False
    if clip_result == '小米录音近静音':
        return True
    if '小米录音与原句匹配不足' not in clip_result:
        return False
    span = re.search(r'原\s+([0-9]+\.[0-9]+)s，有声\s+([0-9]+\.[0-9]+)-([0-9]+\.[0-9]+)s', clip_result)
    if span:
        src_dur = float(span.group(1))
        voiced_dur = float(span.group(3)) - float(span.group(2))
        if src_dur >= 2.0 and voiced_dur < src_dur * 0.55:
            return True
        if '尾 0.00' in clip_result and (src_dur < 2.0 or voiced_dur < src_dur * 0.85):
            return True
        return False
    if '尾 0.00' in clip_result:
        return True
    match = re.search(r'相关系数\s+([0-9]+\.[0-9]+)', clip_result)
    return bool(match and float(match.group(1)) < 0.45)


def stream_packets(inject, data, make_packet, valid):
    """Only the caller polls validity. gRPC iterates packets on a separate thread."""
    cancelled = threading.Event()
    # Android Emulator injectAudio uses a 300ms temporary ring buffer (emulator_controller.proto),
    # and live CommVM captures show QEMU's virtual 8kHz clock drifts between +0.0% and +1.0%
    # vs host monotonic time. Start with 160ms and pace at the drift midpoint.
    # The first paced packet must wait one interval after the initial burst.
    prefill_packets = 8
    pace_interval = 0.0200
    stats = {'count': 0, 'max_gap': 0.0, 'late_35ms': 0, 'elapsed': 0.0}

    def packets():
        start = time.monotonic()
        last_sent = start
        for idx, i in enumerate(range(0, len(data), 320)):
            if cancelled.is_set():
                return
            if idx >= prefill_packets:
                due = start + (idx + 1 - prefill_packets) * pace_interval
                wait = due - time.monotonic()
                if wait > 0 and cancelled.wait(wait):
                    return
            yield make_packet(data[i:i+320])
            now = time.monotonic()
            if idx >= prefill_packets:
                gap = now - last_sent
                if gap > stats['max_gap']:
                    stats['max_gap'] = gap
                if gap > 0.035:
                    stats['late_35ms'] += 1
            last_sent = now
            stats['count'] += 1
        stats['elapsed'] = time.monotonic() - start
        cancelled.wait(max(0, start + len(data)/16000 + .10 - time.monotonic()))

    duration = len(data) / 16000
    call = inject.future(packets(), timeout=max(duration * 1.15 + 4, duration + 5))
    try:
        while not call.done():
            if not valid():
                raise RuntimeError('stopped')
            time.sleep(.03)
        try:
            call.result()
        except Exception:
            print(f"注入异常 · 已提交 {stats['count']}/{len(data)//320} 包 · 未确认接收", flush=True)
            raise
        if len(data) >= 16000 and stats['count'] > 0:
            expected = len(data) / 16000
            print(
                f"发包节拍：{stats['count']} 包 · 最大间隔 {stats['max_gap']*1000:.1f} ms · "
                f">35ms {stats['late_35ms']} 次 · 耗时 {stats['elapsed']:.2f}s（理论 {expected:.2f}s）",
                flush=True,
            )
    finally:
        cancelled.set()
        if not call.done():
            call.cancel()

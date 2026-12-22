"""In-memory diagnostics for an isolated, blank CommVM. Never opens a PTT session."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import time
import threading

import numpy as np

from radio_tx import (compare_audio, isolated_music, padded_audio,
                      preflight, transport, wait_capture_release)

PROBE = '/data/local/tmp/longcheck'
PROBE_SHA = b'8045601503d04b6e39370938a04573ecc64e53e47f5523a1031826bbff120538'


def reference(seed=38, freq_hz=487):
    levels = np.random.default_rng(seed).integers(1400, 10500, 420)
    tone = np.sin(np.arange(42 * 8000) * 2 * np.pi * freq_hz / 8000)
    return (tone * np.repeat(levels, 800)).astype('<i2').tobytes()


def stimulus(compensate_ppm=0, *, ref=None):
    """Precompensate the synthetic tone only, never rescale the captured audio."""
    if not isinstance(compensate_ppm, int) or abs(compensate_ppm) > 10000:
        raise ValueError('expected signed clock error within one percent')
    raw = reference() if ref is None else ref
    if not compensate_ppm:
        return raw
    samples = np.frombuffer(raw, '<i2')
    scale = 1 + compensate_ppm / 1e6
    positions = np.arange(round(len(samples) / scale)) * scale
    return np.rint(np.interp(positions, np.arange(len(samples)), samples)).astype('<i2').tobytes()


def timing_model(offsets_ms, scores):
    """Fit only reliable windows. Never infer drift across a gap or lost match."""
    if len(offsets_ms) != len(scores) or len(scores) < 3:
        raise ValueError('incomplete timing windows')
    if not np.isfinite(scores).all() or min(scores) < .85:
        return dict(timing='unmatched', rate_ppm=None, jumps=[])
    offsets = np.array(offsets_ms, dtype=float)
    steps = np.diff(offsets)
    median_step = float(np.median(steps))
    jumps = [
        dict(window=int(i + 1), delta_ms=round(float(step - median_step), 1))
        for i, step in enumerate(steps)
        if abs(step - median_step) > 20
    ]
    index = np.arange(len(offsets))
    slope, intercept = np.polyfit(index, offsets, 1)
    residual = float(np.max(np.abs(offsets - (intercept + slope * index))))
    # Offsets are quantized in 10 ms steps. A jump beyond two bins is
    # inconsistent with one stable clock even if every window matched.
    if jumps or residual > 20 or float(np.max(np.abs(steps - slope))) > 20:
        return dict(timing='discontinuity', rate_ppm=None, jumps=jumps,
                    residual_ms=round(residual, 1))
    return dict(timing='linear', rate_ppm=round(slope * 1e6 / 3000),
                jumps=[], residual_ms=round(residual, 1))


def calibrate_rate_ppm(reports, *, max_spread_ppm=500):
    """Estimate clock drift only from intact, gap-free, tail-complete linear runs."""
    rates = []
    for rep in reports:
        if (rep.get('timing') != 'linear'
                or rep.get('max_gap_ms', 1) != 0
                or rep.get('window_min', 0) < .85
                or rep.get('tail_ratio', 0) < .7
                or rep.get('rate_ppm') is None):
            continue
        rates.append(int(rep['rate_ppm']))
    if not rates:
        return None
    if max(rates) - min(rates) > max_spread_ppm:
        return None
    est = int(round(float(np.median(rates))))
    return est if abs(est) <= 10000 else None


def parse_hal_event(line):
    """Classify HAL log lines into fixed event kinds without retaining raw text."""
    if b'CommVM capture failed, reopening PCM' in line:
        return 'reopen'
    if b'CommVM capture resumed backoff stage' in line:
        return 'resume'
    if b'pcm_readi failed' in line and b'I/O error' in line:
        return 'io_err'
    if b'CommVMInputV1 ' in line:
        return 'open'
    return None


@contextmanager
def watch_hal_events(command, t0, clock=time.monotonic):
    """Record monotonic numeric timestamps for HAL capture events only."""
    events = []
    proc = subprocess.Popen(
        command + ['logcat', '-T', '1', '-v', 'raw',
                   'android.hardware.audio@7.1-impl.ranchu:I', '*:S'],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )

    def reader():
        for line in proc.stdout:
            kind = parse_hal_event(line)
            if kind is not None:
                events.append(dict(t_ms=round((clock() - t0) * 1000, 1), kind=kind))

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        yield events
    finally:
        proc.kill()
        proc.wait()
        thread.join(timeout=1)


def diagnose(raw, *, ref=None):
    """Only for the continuous synthetic tone. Speech has natural silences."""
    if len(raw) != 51 * 16000:
        raise ValueError('incomplete long capture')
    ref = reference() if ref is None else ref
    report = {}
    try:
        compare_audio(ref, raw, report, verify_tail=True)
        report['global_match'] = True
    except ValueError:
        report['global_match'] = False

    def envelope(data):
        return np.frombuffer(data, '<i2').reshape(-1, 80).astype(float).std(axis=1)

    actual, expected = envelope(raw), envelope(ref)
    active = np.flatnonzero(actual > 500)
    if len(active) < 2:
        raise ValueError('silent long capture')
    offsets, scores = [], []
    # Compare 3-second windows. Separate gradual clock drift from abrupt shifts.
    for start in range(0, len(expected), 300):
        y = expected[start:start+300]
        y = y - y.mean()
        w = np.lib.stride_tricks.sliding_window_view(actual[start:start+540], 300)
        w = w - w.mean(axis=1, keepdims=True)
        corr = (w*y).sum(axis=1) / np.maximum(1, np.linalg.norm(w, axis=1)*np.linalg.norm(y))
        offsets.append(int(corr.argmax())*10)
        scores.append(float(corr.max()))
    diffs = np.diff(active)
    gaps = [
        dict(start_ms=int(active[i] + 1) * 10,
             end_ms=int(active[i + 1]) * 10,
             duration_ms=int(diffs[i] - 1) * 10)
        for i in np.flatnonzero(diffs > 1)
    ]
    gap = int(diffs.max() - 1) * 10
    report.update(timing_model(offsets, scores))
    if gap:
        report.update(timing='gap', rate_ppm=None)
    first_ms = int(active[0]) * 10
    end_ms = int(active[-1] + 1) * 10
    span_ms = end_ms - first_ms
    expected_ms = len(ref) // 16
    rate = report.get('rate_ppm')
    expected_span_ms = expected_ms * (1 + (rate or 0) / 1e6)
    tail_loss_ms = max(0, round(expected_span_ms - span_ms)) if report.get('tail_ratio', 1) < .7 else 0
    failure_modes = []
    if gap:
        failure_modes.append('gap')
    if report['timing'] in ('discontinuity', 'unmatched'):
        failure_modes.append(report['timing'])
    if report.get('tail_ratio', 1) < .7 or tail_loss_ms > 0:
        failure_modes.append('tail_loss')
    if report['timing'] == 'linear' and not report['global_match'] and not failure_modes:
        failure_modes.append('clock_drift')
    report.update(max_gap_ms=gap, gaps=gaps, first_ms=first_ms,
                  end_ms=end_ms, window_scores=scores,
                  span_ms=span_ms, tail_loss_ms=tail_loss_ms,
                  failure_modes=failure_modes,
                  window_min=min(scores), offsets_ms=offsets,
                  drift_ms=offsets[-1]-offsets[0] if report["timing"] == "linear" else None)
    return report


def _iter_timed_packets(data, make_packet, stop, *, pace_interval=None, prefill_packets=8,
                        t0=None, clock=time.monotonic, stats=None):
    """Yield 20 ms packets while recording numeric send-gap and iterator-end timings."""
    start = clock()
    base = start if t0 is None else t0
    last_sent = start
    count = 0
    max_gap_ms = 0.0
    late_35ms = 0
    for idx, pos in enumerate(range(0, len(data), 320)):
        if stop.is_set():
            return
        if pace_interval is not None and idx >= prefill_packets:
            due = start + (idx + 1 - prefill_packets) * pace_interval
            wait = due - clock()
            if wait > 0 and stop.wait(wait):
                return
        yield make_packet(data[pos:pos+320])
        now = clock()
        if idx > 0:
            gap_ms = (now - last_sent) * 1000
            if gap_ms > max_gap_ms:
                max_gap_ms = gap_ms
            if gap_ms > 35.0:
                late_35ms += 1
        last_sent = now
        count += 1
    if stats is not None:
        stats.update(
            packets_sent=count,
            max_send_gap_ms=round(max_gap_ms, 1),
            late_35ms=late_35ms,
            iter_done_ms=round((clock() - base) * 1000, 1),
        )
    if pace_interval is not None:
        stop.wait(max(0.0, start + len(data) / 16000 + .25 - clock()))


def demand_send(stub, pb, signal, healthy, *, t0=None, stats=None):
    """Use only the emulator's blocking queue for pacing. Blank AVD only."""
    data = padded_audio(signal, local_capture=True)
    fmt = pb.AudioFormat(samplingRate=8000, channels=0, format=1,
                         mode=pb.AudioFormat.MODE_UNSPECIFIED)
    stop = threading.Event()
    local_stats = {} if stats is None else stats

    if not healthy():
        raise RuntimeError('cancelled')
    started = time.monotonic()
    base = started if t0 is None else t0
    gen = _iter_timed_packets(
        data, lambda chunk: pb.AudioPacket(format=fmt, audio=chunk), stop,
        pace_interval=None, t0=base, stats=local_stats,
    )
    call = stub.injectAudio.future(gen, timeout=len(data)/16000 + 6)
    try:
        while not call.done():
            if not healthy():
                raise RuntimeError('cancelled')
            time.sleep(.03)
        call.result()
        done_at = time.monotonic()
        local_stats['rpc_done_ms'] = round((done_at - base) * 1000, 1)
        if local_stats.get('packets_sent', 0) * 320 != len(data) or not healthy():
            raise RuntimeError('incomplete injection')
        return round(done_at - started, 3)
    finally:
        stop.set()
        if not call.done():
            call.cancel()


def paced_send(stub, pb, signal, healthy, *, pace_interval=0.0199, prefill_packets=8,
               t0=None, stats=None):
    """Fixed-rate pacing with monotonic send telemetry. Blank AVD only."""
    data = padded_audio(signal, local_capture=True)
    fmt = pb.AudioFormat(samplingRate=8000, channels=0, format=1)
    stop = threading.Event()
    local_stats = {} if stats is None else stats

    if not healthy():
        raise RuntimeError('cancelled')
    started = time.monotonic()
    base = started if t0 is None else t0
    gen = _iter_timed_packets(
        data, lambda chunk: pb.AudioPacket(format=fmt, audio=chunk), stop,
        pace_interval=pace_interval, prefill_packets=prefill_packets,
        t0=base, stats=local_stats,
    )
    duration = len(data) / 16000
    call = stub.injectAudio.future(gen, timeout=max(duration * 1.15 + 4, duration + 5))
    try:
        while not call.done():
            if not healthy():
                raise RuntimeError('cancelled')
            time.sleep(.03)
        call.result()
        done_at = time.monotonic()
        local_stats['rpc_done_ms'] = round((done_at - base) * 1000, 1)
        if local_stats.get('packets_sent', 0) * 320 != len(data) or not healthy():
            raise RuntimeError('incomplete injection')
        return round(done_at - started, 3)
    finally:
        stop.set()
        if not call.done():
            call.cancel()


def capture(runtime, *, demand=False, short=False, drain=False, compensate_ppm=0,
            pace_ms=None):
    t0 = time.monotonic()
    send_stats = {}
    if demand:
        sender = lambda stub, pb, pcm, healthy: demand_send(stub, pb, pcm, healthy, t0=t0, stats=send_stats)
    elif pace_ms is not None:
        sender = lambda stub, pb, pcm, healthy: paced_send(
            stub, pb, pcm, healthy, pace_interval=pace_ms / 1000.0, t0=t0, stats=send_stats)
    else:
        sender = lambda stub, pb, pcm, healthy: paced_send(stub, pb, pcm, healthy, t0=t0, stats=send_stats)
    with transport(runtime, lambda: True, probe_sender=sender) as (profile, cmd, adb, send, _, _, _):
        def blank():
            packages = adb('shell', 'pm list packages').splitlines()
            return (b'package:android' in packages
                    and b'package:com.ifengyu.intercom' not in packages
                    and isolated_music(adb('shell', 'dumpsys audio')))
        if not blank() or adb('shell', 'sha256sum', PROBE).split()[:1] != [PROBE_SHA]:
            raise RuntimeError('requires muted blank AVD and pinned probe')
        timing = {}
        def deliver(pcm, *, local_capture):
            if not local_capture:
                raise ValueError('local probe only')
            elapsed = send(pcm, local_capture=True)
            timing['rpc_s'] = elapsed
            timing.update(send_stats)

        if short:
            preflight(profile, cmd, adb, deliver, blank, timing)
            return timing
        wait_capture_release(adb, blank)
        # Extra trailing silence tests whether queued PCM is lost at RPC close.
        # Keep the reference, 51-second capture and all pass criteria fixed.
        signal = stimulus(compensate_ppm) + (bytes(16000) if drain else b'')
        t0 = time.monotonic()
        send_stats.clear()
        with watch_hal_events(cmd, t0) as hal_events, \
                ThreadPoolExecutor(max_workers=1) as pool, \
                subprocess.Popen(
                    cmd+['shell', '-T', PROBE], stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            result = pool.submit(proc.communicate, timeout=60)
            try:
                time.sleep(.3)
                if proc.poll() is not None or not blank():
                    raise RuntimeError('probe unavailable')
                deliver(signal, local_capture=True)
                raw, err = result.result()
                timing['capture_done_ms'] = round((time.monotonic() - t0) * 1000, 1)
            finally:
                if proc.poll() is None:
                    proc.kill()
        if proc.returncode or b'xruns=0' not in err.splitlines() or not blank():
            raise RuntimeError('invalid capture')
        timing['hal_events'] = hal_events
        return dict(diagnose(raw), **timing)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('--compensate-ppm', type=int, default=0,
                        help='signed clock drift for the synthetic input only')
    parser.add_argument('--demand', action='store_true')
    parser.add_argument('--pace-ms', type=float, default=None,
                        help='fixed send interval in ms (default 19.9 when not --demand)')
    parser.add_argument('--drain', action='store_true',
                        help='append one second of silence to the long stimulus only')
    parser.add_argument('--short-first', action='store_true')
    args = parser.parse_args()
    if abs(args.compensate_ppm) > 10000:
        parser.error('expected signed clock error within one percent')
    if args.demand and args.pace_ms is not None:
        parser.error('--demand and --pace-ms are mutually exclusive')
    if args.short_first:
        for attempt in range(10):
            result = capture(args.runtime.resolve(), demand=args.demand, short=True,
                             pace_ms=args.pace_ms)
            print(json.dumps(dict(short=attempt+1, **result)), flush=True)
    passed = True
    for attempt in range(3):
        metrics = capture(args.runtime.resolve(), demand=args.demand, drain=args.drain,
                          compensate_ppm=args.compensate_ppm, pace_ms=args.pace_ms)
        print(json.dumps(dict(attempt=attempt+1, input_ppm=args.compensate_ppm, **metrics)), flush=True)
        passed &= (metrics['global_match'] and metrics['window_min'] >= .85
                   and metrics['max_gap_ms'] == 0 and abs(metrics['span_ms']-42000) <= 250)
    raise SystemExit(0 if passed else 1)

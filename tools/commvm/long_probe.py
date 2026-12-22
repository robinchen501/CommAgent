"""In-memory diagnostics for an isolated, blank CommVM. Never opens a PTT session."""
import argparse
from concurrent.futures import ThreadPoolExecutor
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


def reference():
    levels = np.random.default_rng(38).integers(1400, 10500, 420)
    tone = np.sin(np.arange(42 * 8000) * 2 * np.pi * 487 / 8000)
    return (tone * np.repeat(levels, 800)).astype('<i2').tobytes()


def stimulus(compensate_ppm=0):
    """Precompensate the synthetic tone only, never rescale the captured audio."""
    if not isinstance(compensate_ppm, int) or abs(compensate_ppm) > 10000:
        raise ValueError('expected signed clock error within one percent')
    raw = reference()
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
        return dict(timing='unmatched', rate_ppm=None)
    offsets = np.array(offsets_ms, dtype=float)
    index = np.arange(len(offsets))
    slope, intercept = np.polyfit(index, offsets, 1)
    residual = np.max(np.abs(offsets - (intercept + slope * index)))
    # Offsets are quantized in 10 ms steps. A jump beyond two bins is
    # inconsistent with one stable clock even if every window matched.
    if residual > 20 or np.max(np.abs(np.diff(offsets) - slope)) > 20:
        return dict(timing='discontinuity', rate_ppm=None)
    return dict(timing='linear', rate_ppm=round(slope * 1e6 / 3000))


def diagnose(raw):
    """Only for the continuous synthetic tone. Speech has natural silences."""
    if len(raw) != 51 * 16000:
        raise ValueError('incomplete long capture')
    ref = reference()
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
    gap = int(np.diff(active).max()-1)*10
    report.update(timing_model(offsets, scores))
    if gap:
        report.update(timing='gap', rate_ppm=None)
    report.update(max_gap_ms=gap, first_ms=int(active[0])*10,
                  end_ms=int(active[-1]+1)*10, window_scores=scores,
                  span_ms=int(active[-1]-active[0]+1)*10,
                  window_min=min(scores), offsets_ms=offsets,
                  drift_ms=offsets[-1]-offsets[0] if report["timing"] == "linear" else None)
    return report


def demand_send(stub, pb, signal, healthy):
    """Use only the emulator's blocking queue for pacing. Blank AVD only."""
    data = padded_audio(signal, local_capture=True)
    fmt = pb.AudioFormat(samplingRate=8000, channels=0, format=1,
                         mode=pb.AudioFormat.MODE_UNSPECIFIED)
    stop = threading.Event()
    count = 0

    def packets():
        nonlocal count
        for pos in range(0, len(data), 320):
            if stop.is_set():
                return
            yield pb.AudioPacket(format=fmt, audio=data[pos:pos+320])
            count += 1

    if not healthy():
        raise RuntimeError('cancelled')
    started = time.monotonic()
    call = stub.injectAudio.future(packets(), timeout=len(data)/16000 + 6)
    try:
        while not call.done():
            if not healthy():
                raise RuntimeError('cancelled')
            time.sleep(.03)
        call.result()
        if count * 320 != len(data) or not healthy():
            raise RuntimeError('incomplete injection')
        return round(time.monotonic() - started, 3)
    finally:
        stop.set()
        if not call.done():
            call.cancel()


def capture(runtime, *, demand=False, short=False, drain=False, compensate_ppm=0):
    sender = demand_send if demand else None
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
            if demand:
                timing['rpc_s'] = elapsed

        if short:
            preflight(profile, cmd, adb, deliver, blank, timing)
            return timing
        wait_capture_release(adb, blank)
        # Extra trailing silence tests whether queued PCM is lost at RPC close.
        # Keep the reference, 51-second capture and all pass criteria fixed.
        signal = stimulus(compensate_ppm) + (bytes(16000) if drain else b'')
        with ThreadPoolExecutor(max_workers=1) as pool, subprocess.Popen(
                cmd+['shell', '-T', PROBE], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            result = pool.submit(proc.communicate, timeout=60)
            try:
                time.sleep(.3)
                if proc.poll() is not None or not blank():
                    raise RuntimeError('probe unavailable')
                deliver(signal, local_capture=True)
                raw, err = result.result()
            finally:
                if proc.poll() is None:
                    proc.kill()
        if proc.returncode or b'xruns=0' not in err.splitlines() or not blank():
            raise RuntimeError('invalid capture')
        return dict(diagnose(raw), **timing)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('--compensate-ppm', type=int, default=0,
                        help='signed clock drift for the synthetic input only')
    parser.add_argument('--demand', action='store_true')
    parser.add_argument('--drain', action='store_true',
                        help='append one second of silence to the long stimulus only')
    parser.add_argument('--short-first', action='store_true')
    args = parser.parse_args()
    if abs(args.compensate_ppm) > 10000:
        parser.error('expected signed clock error within one percent')
    if args.short_first:
        for attempt in range(10):
            result = capture(args.runtime.resolve(), demand=args.demand, short=True)
            print(json.dumps(dict(short=attempt+1, **result)), flush=True)
    passed = True
    for attempt in range(3):
        metrics = capture(args.runtime.resolve(), demand=args.demand, drain=args.drain,
                          compensate_ppm=args.compensate_ppm)
        print(json.dumps(dict(attempt=attempt+1, input_ppm=args.compensate_ppm, **metrics)), flush=True)
        passed &= (metrics['global_match'] and metrics['window_min'] >= .85
                   and metrics['max_gap_ms'] == 0 and abs(metrics['span_ms']-42000) <= 250)
    raise SystemExit(0 if passed else 1)

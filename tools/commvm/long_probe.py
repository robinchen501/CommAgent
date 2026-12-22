"""In-memory diagnostics for an isolated, blank CommVM. Never opens a PTT session."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import time

import numpy as np

from radio_tx import compare_audio, isolated_music, transport, wait_capture_release

PROBE = '/data/local/tmp/longcheck'
PROBE_SHA = b'8045601503d04b6e39370938a04573ecc64e53e47f5523a1031826bbff120538'


def reference():
    levels = np.random.default_rng(38).integers(1400, 10500, 420)
    tone = np.sin(np.arange(42 * 8000) * 2 * np.pi * 487 / 8000)
    return (tone * np.repeat(levels, 800)).astype('<i2').tobytes()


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
    report.update(max_gap_ms=int(np.diff(active).max()-1)*10,
                  span_ms=int(active[-1]-active[0]+1)*10,
                  window_min=min(scores), offsets_ms=offsets,
                  drift_ms=offsets[-1]-offsets[0] if min(scores) >= .85 else None)
    return report


def capture(runtime):
    with transport(runtime, lambda: True) as (_, cmd, adb, send, _, _, _):
        def blank():
            packages = adb('shell', 'pm list packages').splitlines()
            return (b'package:android' in packages
                    and b'package:com.ifengyu.intercom' not in packages
                    and isolated_music(adb('shell', 'dumpsys audio')))
        if not blank() or adb('shell', 'sha256sum', PROBE).split()[:1] != [PROBE_SHA]:
            raise RuntimeError('requires muted blank AVD and pinned probe')
        wait_capture_release(adb, blank)
        signal = reference()
        with ThreadPoolExecutor(max_workers=1) as pool, subprocess.Popen(
                cmd+['shell', '-T', PROBE], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            result = pool.submit(proc.communicate, timeout=60)
            try:
                time.sleep(.3)
                if proc.poll() is not None or not blank():
                    raise RuntimeError('probe unavailable')
                send(signal, local_capture=True)
                raw, err = result.result()
            finally:
                if proc.poll() is None:
                    proc.kill()
        if proc.returncode or b'xruns=0' not in err.splitlines() or not blank():
            raise RuntimeError('invalid capture')
        return diagnose(raw)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    args = parser.parse_args()
    passed = True
    for attempt in range(3):
        metrics = capture(args.runtime.resolve())
        print(json.dumps(dict(attempt=attempt+1, **metrics)), flush=True)
        passed &= (metrics['global_match'] and metrics['window_min'] >= .85
                   and metrics['max_gap_ms'] == 0 and abs(metrics['span_ms']-42000) <= 250)
    raise SystemExit(0 if passed else 1)

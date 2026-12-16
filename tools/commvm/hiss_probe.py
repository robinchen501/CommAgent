"""Offline 8 kHz reference vs Xiaomi AMR-NB. No playback or device access."""
import argparse
import contextlib
import json
from pathlib import Path
import tempfile
import wave

import numpy as np
from reply_gain import prepare_pcm
from audit import HEADER, decode, samples
from decode_opencore import FRAME_SIZES


def modes(raw):
    pos = len(HEADER) if raw.startswith(HEADER) else 0
    out = []
    while pos < len(raw):
        toc = raw[pos]
        mode = (toc >> 3) & 15
        pos += FRAME_SIZES[mode]
        if mode not in (6, 8, 15) or toc & 0x83 or pos > len(raw):
            raise ValueError("expected complete mode 6, SID or no-data frame")
        out.append(mode)
    if not out:
        raise ValueError("empty AMR")
    return np.array(out)


def read(path, library):
    raw = path.read_bytes()
    tags = modes(raw)
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp)/'in.amr', Path(tmp)/'out.wav'
        src.write_bytes(raw if raw.startswith(HEADER) else HEADER + raw)
        with contextlib.redirect_stdout(None):
            decode(library, src, dst)
        with wave.open(str(dst)) as f:
            y = np.frombuffer(f.readframes(f.getnframes()), '<i2')
    return y, tags


def frames(data):
    return data[:len(data)//160*160].astype(float).reshape(-1, 160)


def stats(z):
    if not len(z):
        return dict(count=0)
    rms = np.sqrt(np.mean(z*z, axis=1))
    spec = abs(np.fft.rfft(z*np.hanning(160)))**2
    def db(x):
        return round(float(20*np.log10(max(x/32768, 1e-6))), 2)
    return dict(count=len(z), median_dbfs=db(np.median(rms)),
                p90_dbfs=db(np.percentile(rms, 90)),
                high_dbfs=db(np.sqrt(2*spec[:, 50:79].sum(axis=1).mean()
                                     / (160*np.sum(np.hanning(160)**2)))))


def analyze(x, y, tags):
    a, b = frames(x), frames(y)
    if len(a) < 30 or len(b) < len(a) or len(b) != len(tags):
        raise ValueError("invalid lengths")
    ref = a.std(axis=1)
    active = np.flatnonzero(ref > 400)
    if len(active) < 5 or ref.std() < 1:
        raise ValueError("no usable reference")
    windows = np.lib.stride_tricks.sliding_window_view(b.std(axis=1), len(a))
    centered = windows - windows.mean(axis=1, keepdims=True)
    r = ref - ref.mean()
    scores = np.sum(centered * r, axis=1) / np.maximum(np.linalg.norm(centered, axis=1)*np.linalg.norm(r), 1e-9)
    i = int(scores.argmax())
    if scores[i] < .85:
        raise ValueError("poor match; do not infer noise from unrelated audio")
    aligned = b[i:i+len(a)]
    # Require quiet neighbors to reduce speech leakage from sub-frame offsets.
    quiet = np.zeros(len(a), bool)
    quiet[1:-1] = np.maximum.reduce([ref[:-2], ref[1:-1], ref[2:]]) < 30
    quiet[:active[0]+1] = False
    quiet[active[-1]:] = False
    # Normalize by whole-sentence gain, not the selected output level.
    gain = np.linalg.norm(aligned) / np.linalg.norm(a)
    head = slice(active[0], active[0]+10)
    ratio = np.linalg.norm(aligned[head]) / (gain*np.linalg.norm(a[head]))
    return dict(head_200ms=round(float(ratio), 3), weak_head=bool(ratio < .7),
                offset_ms=i*20, correlation=round(float(scores[i]), 4),
                speech=stats(aligned[active]), pause=stats(aligned[quiet]),
                before=stats(b[:i]), after=stats(b[i+len(a):]),
                by_mode={str(m): stats(b[tags == m]) for m in (6, 8, 15)})


def attenuate(x):
    return np.frombuffer(prepare_pcm(x.astype('<i2').tobytes()), '<i2')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('clips', nargs='+', type=Path)
    parser.add_argument('--prepare-minus3', action='store_true')
    args = parser.parse_args()
    lab = args.runtime/'voice-lab'
    x = samples(lab/'test.pcm', None)
    if len(x) != 36080:
        raise ValueError("unexpected test sentence length")
    for path in args.clips:
        y, tags = read(path, args.runtime/'lib/libopencore-amrnb.0.dylib')
        print(json.dumps(analyze(x, y, tags)))
    if args.prepare_minus3:
        with (lab/'test-minus3.pcm').open('xb') as f:
            f.write(attenuate(x).tobytes())

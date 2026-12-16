"""Offline only. Compare quiet handles of fixed 8 kHz fixtures, or screen a HAL."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'evidence-stage1'))
from decode_opencore import HEADER, decode


def samples(path, library):
    import numpy as np
    raw = path.read_bytes()
    if path.suffix in ('.raw', '.pcm'):
        return np.frombuffer(raw, '<i2')
    if path.suffix != '.amr':
        raise ValueError('expected AMR or 8k mono signed PCM16LE')
    if raw.startswith(HEADER):
        raw = raw[len(HEADER):]
    if len(raw) % 27 or set(raw[::27]) != {0x34}:
        raise ValueError('expected complete good AMR-NB mode 6 frames')
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / 'input.amr'
        source.write_bytes(HEADER + raw)
        wav = source.with_suffix('.wav')
        with contextlib.redirect_stdout(None):
            decode(library, source, wav)
        with wave.open(str(wav)) as f:
            return np.frombuffer(f.readframes(f.getnframes()), '<i2')


def metrics(pcm):
    import numpy as np
    if len(pcm) < 11200:
        raise ValueError('need two non-overlapping 600 ms handles after 200 ms warmup')
    x = pcm.astype(float) / 32768
    def rms(v):
        return float(np.sqrt(np.mean(v*v)))
    def contrast(n):
        # Keep parity aligned to sample zero, even for an odd frame count.
        pairs = 4800 // (2*n)
        def alternating(start):
            offset = start // n * n
            frames = x[offset:offset+2*n*pairs].reshape(pairs, 2, n)
            return (frames[:, 0] - frames[:, 1]).mean(axis=0) * (-1)**(offset//n) / 2
        a, b = alternating(1600), alternating(len(x)-4800)
        coherent = float(a @ b / n)
        norm = rms(a)*rms(b)
        return float(np.sqrt(max(0, coherent))), coherent/norm if norm else 0.0
    level, similarity = contrast(160)
    return dict(seconds=len(x)/8000, rms=rms(x), peak=float(np.max(np.abs(x))),
                head_rms=rms(x[1600:6400]), tail_rms=rms(x[-4800:]),
                alternating_rms=level, similarity=similarity,
                neighbor_rms=[contrast(n)[0] for n in (159, 161)])


def artifact(data, digest):
    if hashlib.sha256(data).hexdigest() != digest.lower():
        raise ValueError('SHA256 mismatch')
    if len(data) < 64 or data[:7] != b'\x7fELF\x02\x01\x01' or struct.unpack_from('<HH', data, 16) != (3, 183):
        raise ValueError('not ELF64 little-endian AArch64 DYN')
    if b'CommVMInputV1 rate=' not in data:
        raise ValueError('missing candidate marker')
    return dict(header_and_marker=True, runtime_verified=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    audio = sub.add_parser('audio')
    audio.add_argument('library', type=Path)
    audio.add_argument('paths', nargs='+', type=Path)
    hal = sub.add_parser('hal')
    hal.add_argument('file', type=Path)
    hal.add_argument('sha256')
    args = parser.parse_args()
    if args.mode == 'hal':
        print(json.dumps(artifact(args.file.read_bytes(), args.sha256)))
    else:
        for index, path in enumerate(args.paths, 1):
            print(index, json.dumps(metrics(samples(path, args.library))))

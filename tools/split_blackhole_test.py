"""Identify three separate short speech regions in a controlled BlackHole test."""
import argparse
from pathlib import Path

import numpy as np

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("pcm", type=Path)
parser.add_argument("--validate-only", action="store_true")
args = parser.parse_args()
rate = 48000
samples = np.fromfile(args.pcm, dtype="<f4").reshape(-1, 2)
if not np.isfinite(samples).all():
    raise SystemExit("Invalid PCM samples")
hop = rate // 50
blocks = samples[:len(samples) // hop * hop].reshape(-1, hop, 2)
active = np.flatnonzero(np.sqrt(np.mean(blocks ** 2, axis=(1, 2))) > 0.003)
regions = []
for frame in active:
    if not regions or frame - regions[-1][1] > 40:
        regions.append([frame, frame])
    else:
        regions[-1][1] = frame
regions = [(max(0, start * hop - rate // 5),
            min(len(samples), (end + 1) * hop + rate // 4))
           for start, end in regions if end - start >= 8]
for index, (start, end) in enumerate(regions, 1):
    print(f"{index}: offset={start/rate:.3f}s duration={(end-start)/rate:.3f}s")
if args.validate_only:
    raise SystemExit(0)
if len(regions) != 3:
    raise SystemExit(f"Expected exactly three speech regions; found {len(regions)}. Nothing submitted.")
if any(end - start > rate * 4 for start, end in regions):
    raise SystemExit("At least one region is longer than the four-second test limit. Nothing submitted.")
for index, (start, end) in enumerate(regions, 1):
    destination = args.pcm.with_name(f"{args.pcm.stem}-clip-{index}.f32")
    with destination.open("xb") as file:
        samples[start:end].tofile(file)

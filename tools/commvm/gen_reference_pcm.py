#!/usr/bin/env python3
"""Generate a deterministic 8 kHz mono s16le reference PCM for CommVM local preflight."""

import hashlib
import math
from pathlib import Path
import struct
import sys

SAMPLE_RATE = 8000
TOTAL_BYTES = 72160  # 4.51 s (36,080 samples)
TOTAL_SAMPLES = TOTAL_BYTES // 2


def build_reference_pcm() -> bytes:
    """Create a 4.51 s modulated speech-band reference (380 ms lead-in, 3.30 s signal, 830 ms tail)."""
    lead_samples = int(0.38 * SAMPLE_RATE)
    tail_samples = int(0.83 * SAMPLE_RATE)
    active_end = TOTAL_SAMPLES - tail_samples
    samples = bytearray(TOTAL_BYTES)
    for idx in range(lead_samples, active_end):
        t = (idx - lead_samples) / SAMPLE_RATE
        # Multi-syllable amplitude envelope (4 Hz + 1.5 Hz) so sliding-window correlation has a sharp peak.
        syllable = 0.55 + 0.45 * math.sin(2 * math.pi * 3.7 * t) * math.cos(2 * math.pi * 1.1 * t)
        carrier = (
            0.55 * math.sin(2 * math.pi * 440.0 * t)
            + 0.30 * math.sin(2 * math.pi * 880.0 * t + 0.4)
            + 0.15 * math.sin(2 * math.pi * 1320.0 * t + 1.1)
        )
        # Soft 20 ms fade-in / fade-out at edges.
        edge = min(1.0, (idx - lead_samples) / 160.0, (active_end - 1 - idx) / 160.0)
        val = int(max(-32767, min(32767, round(11500.0 * edge * syllable * carrier))))
        struct.pack_into("<h", samples, idx * 2, val)
    return bytes(samples)


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <output-pcm-path>", file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = build_reference_pcm()
    out.write_bytes(pcm)
    digest = hashlib.sha256(pcm).hexdigest()
    (out.parent / "reference.sha256").write_text(digest + "\n", encoding="ascii")
    print(f"Wrote {out} ({len(pcm)} bytes, sha256={digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

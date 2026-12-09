"""Decode a local AMR-NB copy with OpenCORE, retaining SID/no-data time."""
import ctypes
import struct
import sys
import wave
from collections import Counter
from pathlib import Path

FRAME_SIZES = (13, 14, 16, 18, 20, 21, 27, 32, 6, 7, 6, 6, 0, 0, 0, 1)
HEADER = b"#!AMR\n"


def decode(library_path, source, destination):
    library = ctypes.CDLL(str(library_path.resolve()))
    library.Decoder_Interface_init.restype = ctypes.c_void_p
    library.Decoder_Interface_Decode.argtypes = (
        ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_short), ctypes.c_int
    )
    library.Decoder_Interface_Decode.restype = None
    library.Decoder_Interface_exit.argtypes = (ctypes.c_void_p,)
    library.Decoder_Interface_exit.restype = None

    stream = source.read_bytes()
    if not stream.startswith(HEADER):
        raise ValueError("Missing AMR-NB header")
    position = len(HEADER)
    counts = Counter()
    samples = (ctypes.c_short * 160)()
    audio = bytearray()
    state = library.Decoder_Interface_init()
    if not state:
        raise RuntimeError("OpenCORE failed to allocate decoder")
    try:
        while position < len(stream):
            toc = stream[position]
            mode = (toc >> 3) & 15
            size = FRAME_SIZES[mode]
            if toc & 0x83 or not size or position + size > len(stream):
                raise ValueError(f"Invalid AMR-NB frame at byte {position}")
            packet = stream[position:position + size]
            library.Decoder_Interface_Decode(state, packet, samples, int(not toc & 4))
            audio.extend(struct.pack("<160h", *samples))
            counts[mode] += 1
            position += size
    finally:
        library.Decoder_Interface_exit(state)

    with wave.open(str(destination), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(audio)
    print(f"Frames by type: {dict(counts)}. Duration: {len(audio) / 16000:.2f} s.")


if __name__ == "__main__":
    decode(*(Path(argument) for argument in sys.argv[1:]))

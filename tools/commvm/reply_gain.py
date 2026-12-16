"""CommVM reply output. Apply once to original mono 8 kHz PCM16LE."""
import struct

DEFAULT_DB = -3


def prepare_pcm(raw, *, original=False):
    if not raw or len(raw) % 2:
        raise ValueError('expected complete PCM16 samples')
    if original:
        return raw
    scale = 10 ** (DEFAULT_DB / 20)
    result = bytearray(len(raw))
    for i, (sample,) in enumerate(struct.iter_unpack('<h', raw)):
        struct.pack_into('<h', result, 2*i, round(sample * scale))
    return bytes(result)

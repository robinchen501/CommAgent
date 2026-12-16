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


def soften_pauses(raw):
    """Optional 20 ms lookahead gate. Only attenuate sustained sub -60 dBFS gaps."""
    import numpy as np
    x = np.frombuffer(raw, '<i2').astype(float)
    if not len(x):
        raise ValueError('missing samples')
    level = np.sqrt(np.mean(np.pad(x, (0, -len(x) % 160)).reshape(-1, 160)**2, axis=1))
    quiet = level < 32
    inside = np.zeros(len(level), bool)
    inside[1:-1] = quiet[:-2] & quiet[1:-1] & quiet[2:]
    gain = np.interp(np.arange(len(x)), 80 + 160*np.arange(len(level)),
                     np.where(inside, 0.5, 1.0))
    return np.rint(x*gain).astype('<i2').tobytes()

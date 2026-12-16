"""Controlled AMR-NB comparisons. No device, network or output audio."""
from pathlib import Path
import sys
import numpy as np
from phase_link import compare
from audit import metrics, samples


def cases(source, seed=17, sigma=1600):
    if source.dtype != np.dtype('<i2') or source.ndim != 1 or source.size % 1280:
        raise ValueError('expected complete groups of 256 and 320 samples')
    blocks = source.reshape(-1, 256)
    rng = np.random.default_rng(seed)
    noise = rng.normal(0, sigma, (len(blocks), 64)).clip(-32768,32767).astype('<i2')
    yield 'continuous', source.copy()
    for name, tail in [('zero', np.zeros_like(noise)), ('repeat', blocks[:, -64:]),
                       ('random', noise), ('fixed', np.broadcast_to(noise[0], noise.shape))]:
        yield name, np.column_stack((blocks, tail)).ravel()
    # Same recurring distortion, with no change in the speech time base.
    mixed = source.astype(np.int32).reshape(-1, 320)
    mixed[:, -64:] += noise[0]
    yield 'additive', mixed.clip(-32768, 32767).astype('<i2').ravel()


def report(name, ref, y):
    link = compare(ref, y)
    level = metrics(y)['alternating_rms']
    print(name, 'blocks', link['voting_blocks'], 'cluster', link['best_cluster'],
          'offset', link['peak_offset'] if level > .001 else 'n/a',
          'alternating=%.7f' % level, flush=True)


if __name__ == '__main__':
    import check
    root = Path(sys.argv[1]).resolve()
    check.RT = root
    ref = samples(root/'voice-lab/test.pcm', None)
    if len(ref) != 36080:
        raise ValueError('unexpected fixture')
    source = np.pad(ref, (5120, 46080-5120-len(ref)))
    for name, pcm in cases(source):
        report(name, ref, check.roundtrip(pcm))
    for i, clip in enumerate(sys.argv[2:]):
        report('history-%d' % i, ref, samples(Path(clip), root/'lib/libopencore-amrnb.0.dylib'))

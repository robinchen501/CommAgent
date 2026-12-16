import unittest
import numpy as np
from reply_gain import soften_pauses
from hiss_probe import analyze


class AudioChecks(unittest.TestCase):
    def test_pause(self):
        a = np.repeat(np.array([4000, 10, 4000, 20, 20, 20, 20, 4000], '<i2'), 160)
        b = np.frombuffer(soften_pauses(a.tobytes()), '<i2')
        np.testing.assert_array_equal(a[:480], b[:480])
        np.testing.assert_array_equal(a[-160:], b[-160:])
        self.assertEqual(b[800], 10)

    def test_weak_head(self):
        a = np.random.default_rng(8).normal(0, 3000, 16000)
        a[6000:10000] = 0
        b = a*.7
        tags = np.full(100, 6)
        self.assertFalse(analyze(a, b, tags)['weak_head'])
        b[:1600] *= .35
        self.assertTrue(analyze(a, b, tags)['weak_head'])

import unittest
import numpy as np
from hiss_probe import analyze, attenuate, modes


class ProbeTests(unittest.TestCase):
    def test_packets(self):
        raw = bytes([0x34])+bytes(26)+bytes([0x44])+bytes(5)+bytes([0x7c])
        np.testing.assert_array_equal(modes(raw), [6, 8, 15])
        for invalid in (b'', raw[:-2], b'\x90'):
            with self.assertRaises(ValueError):
                modes(invalid)

    def test_gain(self):
        x = np.array([-32768, 0, 32767], '<i2')
        y = attenuate(x)
        self.assertEqual(y.shape, x.shape)
        self.assertEqual(y[1], 0)
        self.assertAlmostEqual(20*np.log10(y[2]/x[2]), -3, places=3)

    def test_interior_noise(self):
        rng = np.random.default_rng(42)
        x = rng.normal(0, 3000, (50, 160))
        x[18:30] = 0
        y = np.pad(x, ((4, 5), (0, 0)))
        tags = np.full(len(y), 6)
        baseline = analyze(x.ravel(), y.ravel(), tags)
        self.assertEqual(baseline['offset_ms'], 80)
        self.assertEqual(baseline['pause']['count'], 10)
        y[22:34] = rng.normal(0, 100, (12, 160))
        noisy = analyze(x.ravel(), y.ravel(), tags)
        self.assertGreater(noisy['pause']['high_dbfs'], -60)
        self.assertEqual(noisy['after'], baseline['after'])
        with self.assertRaises(ValueError):
            analyze(x.ravel(), np.zeros(y.size), tags)

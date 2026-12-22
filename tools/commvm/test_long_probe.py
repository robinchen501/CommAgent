import unittest
import numpy as np
from long_probe import diagnose, reference


class LongProbeTests(unittest.TestCase):
    def test_alignment_and_drift(self):
        x = np.frombuffer(reference(), '<i2')
        for stretch in (1, 1.005):
            y = x[np.floor(np.arange(len(x)*stretch)/stretch).astype(int).clip(max=len(x)-1)]
            report = diagnose((bytes(8000)+y.tobytes()).ljust(816000, b'\0'))
            self.assertEqual(report['max_gap_ms'], 0)
            self.assertGreater(report['window_min'], .85)
            self.assertAlmostEqual(report['drift_ms'], (stretch-1)*39000, delta=10)

    def test_gap_and_tail(self):
        raw = bytearray((bytes(8000)+reference()).ljust(816000, b'\0'))
        raw[160000:162080] = bytes(2080)
        self.assertEqual(diagnose(raw)['max_gap_ms'], 130)
        raw[320000:] = bytes(len(raw)-320000)
        report = diagnose(raw)
        self.assertFalse(report['global_match'])
        self.assertIsNone(report['drift_ms'])

    def test_invalid(self):
        for data in (b'', bytes(816000)):
            with self.assertRaises(ValueError):
                diagnose(data)

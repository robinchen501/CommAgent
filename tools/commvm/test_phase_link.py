import unittest
import numpy as np
from phase_link import compare


class PhaseLink(unittest.TestCase):
    def test_known_gap_and_controls(self):
        rng = np.random.default_rng(17)
        source = np.zeros((72,256))
        source[20:52] = rng.normal(0,3000,(32,256))
        noise = rng.normal(0,500,64)
        broken = np.column_stack((source,np.tile(noise,(72,1)))).flatten()
        for shift in (0, 48, 160):
            result = compare(source.flatten(),np.roll(broken,shift))
            self.assertEqual(result['quiet_phase'], (256+shift)%320)
            self.assertGreater(result['near_quiet'], 25)
            self.assertEqual(result['opposite'],0)
        plain = np.pad(source.flatten(), (3200,3200))
        self.assertEqual(compare(source.flatten(),plain)['voting_blocks'],0)
        periodic = plain + np.tile(np.r_[np.zeros(256),noise],len(plain)//320+1)[:len(plain)]
        self.assertEqual(compare(source.flatten(),periodic)['voting_blocks'],0)

    def test_short(self):
        with self.assertRaises(ValueError):
            compare(np.zeros(300),np.zeros(300))

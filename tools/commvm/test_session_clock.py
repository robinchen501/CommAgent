import unittest
import numpy as np
from session_clock import fit, paired


class ClockTest(unittest.TestCase):
    def test_known_clock(self):
        db = np.random.default_rng(81).uniform(-38,-5,36)
        for width in (400,500):
            signal = np.repeat(32768*10**(db/20),width)
            pcm = np.pad(signal,(4000,12000))
            offset, train, held = fit(db,pcm,width)
            self.assertEqual(offset,500)
            self.assertGreater(min(train,held),.999)
            changed = pcm.copy()
            changed[4000+18*width:] = 0
            self.assertEqual(fit(db,changed,width)[0],offset)

    def test_mismatch(self):
        a = ('a',1,1,1,np.array([1,2]))
        for b in [('b',2,2,1,a[4]), ('a',2,2,1,np.array([2,1]))]:
            with self.assertRaises(ValueError):
                paired(a,b)
        with self.assertRaises(ValueError):
            fit(np.zeros(36),np.zeros(31000),400)

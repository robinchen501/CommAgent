import unittest
import numpy as np
from fault_matrix import cases


class FaultTest(unittest.TestCase):
    def test_layout(self):
        original = np.arange(1280, dtype='<i2')
        x = original.copy()
        rows = dict(cases(x))
        np.testing.assert_array_equal(x, original)
        np.testing.assert_array_equal(rows['continuous'], original)
        for name in ['zero','repeat','random','fixed']:
            frames = rows[name].reshape(-1,320)
            np.testing.assert_array_equal(frames[:,:256].ravel(), original)
            tail = frames[:,256:]
            if name == 'fixed':
                self.assertTrue((tail == tail[0]).all() and tail.any())
            if name == 'random':
                self.assertFalse((tail == tail[0]).all())
        self.assertEqual(len(rows['additive']), len(x))

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            list(cases(np.zeros(320, dtype='<i2')))

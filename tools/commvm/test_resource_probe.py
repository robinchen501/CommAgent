import unittest
from resource_probe import sample, summarize


class ProbeTest(unittest.TestCase):
    def test_values(self):
        self.assertEqual(sample('7 2048 9.8 /a b/qemu-system-aarch64', 7), (7, 2, 9.8))
        self.assertEqual(summarize(list(range(20))), (9.5, 18, 19, 19))

    def test_headless(self):
        row = "7 2048 9.8 /a/qemu-system-aarch64"
        self.assertEqual(sample(row + "-headless", 7), (7, 2, 9.8))
        with self.assertRaises(ValueError):
            sample(row + "\n" + row + "-headless", 7)
        with self.assertRaises(ValueError):
            sample(row + "-headless-helper")

    def test_identity(self):
        row = '7 2048 9.8 /a/qemu-system-aarch64\n'
        for data, pid in [('', None), (row*2, None), (row, 8)]:
            with self.assertRaises(ValueError):
                sample(data, pid)

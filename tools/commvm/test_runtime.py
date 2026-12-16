import unittest
from check_runtime import validate


class RuntimeTest(unittest.TestCase):
    def test_geometry(self):
        active = "Standby: no\nSample rate: 8000 Hz\nHAL frame count: 160\n"
        mark = "I ranchu: CommVMInputV1 rate=8000 frames=160 periods=2 size=80 buffer=160\n"
        validate(active + mark)
        for bad in (active, mark, active + active + mark, active + mark * 2,
                    active.replace('160', '128') + mark, active.replace('no', 'yes') + mark,
                    active + mark.replace('buffer=160', 'buffer=320')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(bad)

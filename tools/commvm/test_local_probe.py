import unittest
from unittest.mock import patch

import local_probe


class LocalProbeTests(unittest.TestCase):
    def test_sequence(self):
        for failure in (None, 6):
            with self.subTest(failure=failure), patch.object(local_probe, 'transport') as connect, \
                    patch.object(local_probe, 'preflight') as probe, patch('builtins.print'):
                connect.return_value.__enter__.return_value = (None,) * 7
                if failure:
                    probe.side_effect = [1.] * (failure-1) + [ValueError('silent probe')]
                    with self.assertRaisesRegex(ValueError, 'silent probe'):
                        local_probe.run(None)
                else:
                    local_probe.run(None)
                self.assertEqual(probe.call_count, failure or 10)
                self.assertEqual(connect.call_count, failure or 10)

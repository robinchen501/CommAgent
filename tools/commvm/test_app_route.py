import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ptt_android_live as live
from commvm.radio_tx import new_clip


class AppRouteTests(unittest.TestCase):
    def test_route(self):
        route = ("- STREAM_MUSIC:\n Muted: false\n streamVolume:5\n"
                 " Current: 2 (speaker): 0, 40000000 (default): 5\n"
                 " Devices: remote_submix(8000)\n")
        with patch.object(live, 'lab_adb', return_value=route):
            self.assertEqual(live.submix_volume(), 5)
        for bad in [route.replace('false','true'), route.replace('speaker): 0','speaker): 4'),
                    route.replace('remote_submix(8000)','speaker(2)')]:
            with patch.object(live, 'lab_adb', return_value=bad) as adb:
                self.assertFalse(live.ensure_submix_volume())
                adb.assert_called_once()

    @patch('commvm.radio_tx.time.sleep')
    def test_cache(self, sleep):
        for listing, second in [(b'1\n2',b'a'),(b'1',b'b')]:
            with self.assertRaises(ValueError):
                new_clip(Mock(side_effect=[b'1',b'a',second,listing]), set())
        self.assertEqual(new_clip(Mock(side_effect=[b'1',b'a',b'a',b'1']), set()), b'a')

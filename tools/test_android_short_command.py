import unittest

from ptt_android_live import dictation_end_event


class ShortCommandTests(unittest.TestCase):
    def test_silent_press_exits_without_sending(self):
        self.assertEqual(dictation_end_event(0), "PTT_DIRECT_END_EMPTY")

    def test_short_endings_reach_text_validation(self):
        # 8 frames = 160 ms in the reported standalone "完毕" case.
        for frames in (1, 8, 11, 12, 33, 3000):
            with self.subTest(frames=frames):
                self.assertEqual(dictation_end_event(frames), "PTT_DIRECT_END")

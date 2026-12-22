import unittest

import numpy as np

from ptt_android_live import PCM_GAIN, RAW_FRAME_BYTES, s16_stereo_to_f32_mono


def reference(raw, gain=PCM_GAIN):
    stereo = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32)
    mono = stereo.mean(axis=1) * (gain / 32768.0)
    np.clip(mono, -0.95, 0.95, out=mono)
    rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
    return mono, mono.astype("<f4").tobytes(), rms


class LivePCMTest(unittest.TestCase):
    def test_matches_reference(self):
        rng = np.random.default_rng(38)
        edges = np.array([[-32768, -32768], [32767, 32767], [-1, 1],
                          [0, 1], [-32768, 32767]], dtype="<i2")
        for raw in (b'', edges.tobytes(), bytes(RAW_FRAME_BYTES),
                    rng.bytes(RAW_FRAME_BYTES), rng.bytes(4 * 17)):
            for gain in (PCM_GAIN, 0.0, 1.0, 2.73):
                expected = reference(raw, gain)
                actual = s16_stereo_to_f32_mono(raw, gain)
                np.testing.assert_array_equal(actual[0], expected[0])
                self.assertEqual(actual[1:], expected[1:])

    def test_silent_frames_are_independent_and_preserve_onset(self):
        raw = bytes(RAW_FRAME_BYTES)
        first = s16_stereo_to_f32_mono(raw)
        first[0][0] = 1
        self.assertEqual(s16_stereo_to_f32_mono(raw)[0][0], 0)
        for offset in (0, RAW_FRAME_BYTES - 1):
            frame = bytearray(raw)
            frame[offset] = 1
            self.assertGreater(s16_stereo_to_f32_mono(frame)[2], 0)

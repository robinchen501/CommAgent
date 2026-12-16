import io
import struct
import unittest
from unittest.mock import patch
from reply_gain import prepare_pcm
from reply_queue import run
from test_reply_queue import event


class GainTests(unittest.TestCase):
    def test_bounds(self):
        for bad in (b'', b'x'):
            with self.assertRaises(ValueError):
                prepare_pcm(bad)
        raw = struct.pack('<3h', -32768, 0, 32767)
        self.assertEqual(struct.unpack('<3h', prepare_pcm(raw)), (-23198, 0, 23197))

    def test_once_before_framing(self):
        raw = struct.pack('<h', 10000)
        for original, expected in [(False, 7079), (True, 10000)]:
            sink = io.BytesIO()
            with patch('reply_queue.render', return_value=raw), patch('reply_queue.subprocess.run') as feed:
                feed.return_value.stdout = struct.pack('<h', expected) + bytes(318)
                run([event()], 'feed', sink, original=original)
                self.assertEqual(sink.getvalue(), feed.return_value.stdout)

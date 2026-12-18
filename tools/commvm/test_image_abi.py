import io
import unittest
from image_abi import compare, partition

QUERY = 'pcm_get_buffer_size'
STOCK = ('hal', {'alsa'}, {'pcm_open'}, {'factory'})
NEW = ('hal', {'alsa'}, {'pcm_open', QUERY}, {'factory'})


class Screen(unittest.TestCase):
    def test_query(self):
        compare(STOCK, NEW, {QUERY})

    def test_unreviewed(self):
        for index, value in enumerate(('other', {'alsa', 'other'}, {QUERY, 'unknown'}, set())):
            bad = list(NEW)
            bad[index] = value
            with self.subTest(index=index), self.assertRaises(ValueError):
                compare(STOCK, bad, {QUERY})

    def test_missing(self):
        with self.assertRaises(ValueError):
            compare(STOCK, STOCK, {QUERY})
        with self.assertRaises(ValueError):
            compare(STOCK, NEW, set())

    def test_unknown_image(self):
        for name in ['vendor', 'system']:
            with self.assertRaises(ValueError):
                partition(io.BytesIO(b'not an SDK image'), name)

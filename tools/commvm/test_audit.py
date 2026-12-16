import hashlib
import tempfile
import unittest
from pathlib import Path
import numpy as np
from audit import metrics, artifact, samples


class AuditTest(unittest.TestCase):
    def test_parity(self):
        pattern = np.arange(160) * 30
        self.assertEqual(metrics(np.tile(pattern, 91))['alternating_rms'], 0)
        for n in (90, 91):
            x = np.tile(np.r_[pattern, -pattern], 46)[:n*160]
            result = metrics(x)
            self.assertAlmostEqual(result['similarity'], 1)
            self.assertAlmostEqual(result['alternating_rms'], np.std(np.r_[pattern,-pattern])/32768)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            metrics(np.zeros(1000))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'test.amr'
            for data in (bytes(27), b'4'*26, b'#!AMR\n'):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    samples(path, None)

    def test_header_only(self):
        data = b'\x7fELF\x02\x01\x01'+bytes(9)+b'\x03\x00\xb7\x00'+bytes(44)
        candidate = data + b'CommVMInputV1 rate='
        digest = hashlib.sha256(candidate).hexdigest()
        self.assertFalse(artifact(candidate, digest)['runtime_verified'])
        for invalid in (data, candidate[1:], candidate.replace(b'\xb7', b'\x3e')):
            with self.assertRaises(ValueError):
                artifact(invalid, hashlib.sha256(invalid).hexdigest())
        with self.assertRaises(ValueError):
            artifact(data, digest)

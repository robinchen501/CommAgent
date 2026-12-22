import unittest
import numpy as np
from long_probe import diagnose, reference


class LongProbeTests(unittest.TestCase):
    def test_alignment_and_drift(self):
        x = np.frombuffer(reference(), '<i2')
        for stretch in (1, 1.005):
            y = x[np.floor(np.arange(len(x)*stretch)/stretch).astype(int).clip(max=len(x)-1)]
            report = diagnose((bytes(8000)+y.tobytes()).ljust(816000, b'\0'))
            self.assertEqual(report['max_gap_ms'], 0)
            self.assertGreater(report['window_min'], .85)
            self.assertAlmostEqual(report['drift_ms'], (stretch-1)*39000, delta=10)

    def test_gap_and_tail(self):
        raw = bytearray((bytes(8000)+reference()).ljust(816000, b'\0'))
        raw[160000:162080] = bytes(2080)
        self.assertEqual(diagnose(raw)['max_gap_ms'], 130)
        raw[320000:] = bytes(len(raw)-320000)
        report = diagnose(raw)
        self.assertFalse(report['global_match'])
        self.assertIsNone(report['drift_ms'])

    def test_invalid(self):
        for data in (b'', bytes(816000)):
            with self.assertRaises(ValueError):
                diagnose(data)

    def test_demand_blocks_without_extra_pacing(self):
        from long_probe import demand_send, padded_audio
        from unittest.mock import Mock
        stub, pb = Mock(), Mock()
        pb.AudioPacket.side_effect = lambda format, audio: audio
        call = Mock()
        call.done.return_value = True
        sent = []
        def consume(it, timeout):
            sent.extend(it)
            return call
        stub.injectAudio.future.side_effect = consume
        signal = bytes(range(256))*7
        demand_send(stub, pb, signal, lambda: True)
        self.assertEqual(b''.join(sent), padded_audio(signal, local_capture=True))
        self.assertEqual(pb.AudioFormat.call_args.kwargs['mode'], pb.AudioFormat.MODE_UNSPECIFIED)
        call.cancel.assert_not_called()

    def test_cancel_stops_queue_and_partial_is_rejected(self):
        from long_probe import demand_send
        from unittest.mock import Mock
        stub, pb = Mock(), Mock()
        call = stub.injectAudio.future.return_value
        call.done.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            demand_send(stub, pb, b'xx', iter([True, False]).__next__)
        call.cancel.assert_called_once()
        self.assertEqual(list(stub.injectAudio.future.call_args.args[0]), [])
        call.done.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            demand_send(stub, pb, b'xx', lambda: True)

    def test_refuse_installed_intercom_and_non_capture_sender(self):
        from contextlib import nullcontext
        from pathlib import Path
        from unittest.mock import Mock, patch
        from long_probe import capture
        from radio_tx import transport
        adb = Mock(return_value=b'package:android\npackage:com.ifengyu.intercom\n')
        inject = Mock()
        with patch('long_probe.transport', return_value=nullcontext(
                (None, None, adb, inject, None, None, None))):
            with self.assertRaisesRegex(RuntimeError, 'blank'):
                capture(Path('.'), demand=True)
        inject.assert_not_called()
        with patch('radio_tx.subprocess.check_output', side_effect=[b'CommVM\n', b'']), \
                patch('radio_tx.isolated_music', return_value=True), \
                patch('radio_tx.capture_guard', return_value=nullcontext(lambda: True)):
            with transport(Path('.'), lambda: True, (None, None), probe_sender=inject) as ctx:
                for options in ({}, dict(local_capture=True, continuation=True)):
                    with self.assertRaisesRegex(ValueError, 'local probe only'):
                        ctx[3](b'xx', **options)
                inject.assert_not_called()
                ctx[3](b'xx', local_capture=True)
                inject.assert_called_once()

    def test_linear_clock_vs_jump_and_ambiguous_alignment(self):
        from long_probe import timing_model
        # Three-second windows, offsets quantized to 10 ms.
        offsets = [560, 570, 590, 610, 620, 640, 650, 670, 690, 710, 720, 740, 760, 780]
        scores = [.95]*len(offsets)
        result = timing_model(offsets, scores)
        self.assertEqual(result['timing'], 'linear')
        self.assertAlmostEqual(result['rate_ppm'], 5600, delta=200)
        offsets[7:] = [v-120 for v in offsets[7:]]
        result = timing_model(offsets, scores)
        self.assertEqual(result['timing'], 'discontinuity')
        self.assertIsNone(result['rate_ppm'])
        scores[7] = .4
        self.assertEqual(timing_model(offsets, scores)['timing'], 'unmatched')

    def test_input_compensation_against_measured_clock_range(self):
        from long_probe import stimulus
        self.assertEqual(stimulus(), reference())
        for invalid in (10001, -10001, float('nan')):
            with self.assertRaises(ValueError):
                stimulus(invalid)

        def simulate(source, ppm):
            x = np.frombuffer(source, '<i2')
            n = round(len(x)*(1+ppm/1e6))
            y = x[np.arange(n)*len(x)//n]
            return bytearray((bytes(8000)+y.tobytes()).ljust(816000, b'\0'))

        signal = stimulus(5600)
        for ppm in (5421, 5626, 5685):
            with self.subTest(ppm=ppm):
                self.assertFalse(diagnose(simulate(reference(), ppm))['global_match'])
                raw = simulate(signal, ppm)
                report = diagnose(raw)
                self.assertTrue(report['global_match'])
                self.assertGreater(report['window_min'], .85)
                self.assertEqual(report['max_gap_ms'], 0)
                raw[160000:162080] = bytes(2080)
                self.assertEqual(diagnose(raw)['timing'], 'gap')
                raw[650000:] = bytes(len(raw)-650000)
                self.assertFalse(diagnose(raw)['global_match'])

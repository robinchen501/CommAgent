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

    def test_offline_fault_separation_and_independent_calibration(self):
        from long_probe import calibrate_rate_ppm, stimulus

        def sim_drift(source, ppm, lead_bytes=8000):
            x = np.frombuffer(source, '<i2')
            n = round(len(x) * (1 + ppm / 1e6))
            y = x[np.arange(n) * len(x) // n]
            return bytearray((bytes(lead_bytes) + y.tobytes()).ljust(816000, b'\0'))

        # 1. Zero drift: uncompensated passes; fixed +5600 ppm degrades match.
        zero_ok = diagnose(sim_drift(reference(), 0))
        self.assertTrue(zero_ok['global_match'])
        self.assertEqual(zero_ok['timing'], 'linear')
        self.assertEqual(zero_ok['failure_modes'], [])
        self.assertEqual(zero_ok['tail_loss_ms'], 0)
        zero_overcomp = diagnose(sim_drift(stimulus(5600), 0))
        self.assertFalse(zero_overcomp['global_match'])
        self.assertEqual(zero_overcomp['timing'], 'linear')
        self.assertLess(zero_overcomp['rate_ppm'], -5000)

        # 2. Abrupt sample drop (without silence):
        #    - at a 3s window boundary (18.0s = 144000 samples) -> discontinuity, rate_ppm=None
        #    - mid-window (20.0s = 160000 samples) -> unmatched, rate_ppm=None
        src = np.frombuffer(reference(), '<i2')
        dropped_boundary = np.concatenate([src[:144000], src[144000 + 960:]])  # drop 120 ms at 18s
        drop_rep = diagnose((bytes(8000) + dropped_boundary.tobytes()).ljust(816000, b'\0'))
        self.assertEqual(drop_rep['timing'], 'discontinuity')
        self.assertIsNone(drop_rep['rate_ppm'])
        self.assertTrue(any(j['delta_ms'] <= -100 for j in drop_rep['jumps']))
        self.assertIn('discontinuity', drop_rep['failure_modes'])
        dropped_mid = np.concatenate([src[:160000], src[160000 + 960:]])  # drop 120 ms at 20s
        mid_rep = diagnose((bytes(8000) + dropped_mid.tobytes()).ljust(816000, b'\0'))
        self.assertEqual(mid_rep['timing'], 'unmatched')
        self.assertIsNone(mid_rep['rate_ppm'])

        # 3. Mid-stream sample duplication (120 ms repeat at 18.0s) -> discontinuity, positive jump.
        duped = np.concatenate([src[:144000], src[144000 - 960:144000], src[144000:]])
        dup_rep = diagnose((bytes(8000) + duped.tobytes()).ljust(816000, b'\0'))
        self.assertEqual(dup_rep['timing'], 'discontinuity')
        self.assertIsNone(dup_rep['rate_ppm'])
        self.assertTrue(any(j['delta_ms'] >= 100 for j in dup_rep['jumps']))

        # 4. Mid-stream silence gap (130 ms) -> gap list populated, rate_ppm=None.
        gapped = bytearray((bytes(8000) + reference()).ljust(816000, b'\0'))
        gapped[160000:162080] = bytes(2080)
        gap_rep = diagnose(gapped)
        self.assertEqual(gap_rep['timing'], 'gap')
        self.assertIsNone(gap_rep['rate_ppm'])
        self.assertEqual(len(gap_rep['gaps']), 1)
        self.assertEqual(gap_rep['gaps'][0]['duration_ms'], 130)
        self.assertIn('gap', gap_rep['failure_modes'])

        # 5. Tail truncation (last 350 ms dropped at RPC close) -> tail_loss detected.
        trunc = bytearray((bytes(8000) + reference()[:-5600]).ljust(816000, b'\0'))
        trunc_rep = diagnose(trunc)
        self.assertFalse(trunc_rep['global_match'])
        self.assertIn('tail_loss', trunc_rep['failure_modes'])
        self.assertGreaterEqual(trunc_rep['tail_loss_ms'], 300)

        # 6. Calibrate from clean linear runs only (rejecting gap/jump/trunc/spread),
        # then validate on an independent waveform (different seed and frequency).
        clean_runs = [diagnose(sim_drift(reference(), p)) for p in (5421, 5626, 5685)]
        for r in clean_runs:
            self.assertEqual(r['failure_modes'], ['clock_drift'])
        cal_ppm = calibrate_rate_ppm(clean_runs + [drop_rep, dup_rep, gap_rep, trunc_rep])
        self.assertIsNotNone(cal_ppm)
        self.assertAlmostEqual(cal_ppm, 5600, delta=150)
        # Inconsistent clock spread (> 500 ppm) must refuse calibration.
        self.assertIsNone(calibrate_rate_ppm([zero_ok, clean_runs[0]]))

        indep_ref = reference(seed=91, freq_hz=631)
        indep_stim = stimulus(cal_ppm, ref=indep_ref)
        for ppm in (5421, 5626, 5685):
            with self.subTest(independent_ppm=ppm):
                uncomp = diagnose(sim_drift(indep_ref, ppm), ref=indep_ref)
                self.assertFalse(uncomp['global_match'])
                comp = diagnose(sim_drift(indep_stim, ppm), ref=indep_ref)
                self.assertTrue(comp['global_match'])
                self.assertEqual(comp['max_gap_ms'], 0)
                self.assertEqual(comp['tail_loss_ms'], 0)
                self.assertGreater(comp['window_min'], .85)

    def test_hal_event_parser_and_send_telemetry(self):
        from long_probe import demand_send, paced_send, parse_hal_event
        from unittest.mock import Mock

        self.assertEqual(parse_hal_event(b'CommVM capture failed, reopening PCM'), 'reopen')
        self.assertEqual(parse_hal_event(b'CommVM capture resumed backoff stage 2'), 'resume')
        self.assertEqual(parse_hal_event(b'pcm_readi failed: I/O error'), 'io_err')
        self.assertEqual(parse_hal_event(b'CommVMInputV1 rate=8000 frames=80'), 'open')
        self.assertIsNone(parse_hal_event(b'unrelated chat or system line'))

        for sender in (demand_send, lambda s, p, sig, h, **kw: paced_send(
                s, p, sig, h, pace_interval=0.0, **kw)):
            stub, pb = Mock(), Mock()
            pb.AudioPacket.side_effect = lambda format, audio: audio
            call = Mock()
            call.done.return_value = True
            stub.injectAudio.future.side_effect = lambda it, timeout: (list(it), call)[1]
            stats = {}
            sender(stub, pb, bytes(640), lambda: True, stats=stats)
            self.assertGreater(stats['packets_sent'], 0)
            self.assertIn('max_send_gap_ms', stats)
            self.assertIn('late_35ms', stats)
            self.assertIn('iter_done_ms', stats)
            self.assertIn('rpc_done_ms', stats)
            self.assertGreaterEqual(stats['rpc_done_ms'], stats['iter_done_ms'])

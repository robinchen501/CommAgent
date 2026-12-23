import unittest
from radio_tx import button, hold


class RadioTests(unittest.TestCase):
    def test_verified_tail_never_replays_from_start(self):
        from radio_tx import verified_tail_offset
        import numpy as np
        rng = np.random.default_rng(42)
        frames = (rng.normal(size=(1500,160))*rng.uniform(100,4000,(1500,1))).astype('<i2')
        frames[1040:1050] = 0
        src = frames.tobytes()
        captured = bytes(30*320)+src[:1100*320]+bytes(15*320)
        self.assertEqual(verified_tail_offset(src, captured), 1047*320)
        self.assertEqual(verified_tail_offset(src, src[:300*320]), 0)
        self.assertEqual(verified_tail_offset(src, bytes(900*320)), 0)
        self.assertEqual(verified_tail_offset(src, src[:900*320]), 0)
        self.assertEqual(verified_tail_offset(src+src, captured), 0)

    def test_resume_with_amr_phase_and_noisy_pause(self):
        import radio_tx as tx
        import numpy as np
        rng = np.random.default_rng(5588)
        f = (rng.normal(size=(1600,160))*rng.uniform(600,3000,(1600,1))).astype('<i2')
        f[1150:1152] = rng.choice([-85, 85], (2,160))
        src = f.tobytes()
        rec = bytes(13040)+src[:1200*320]+bytes(9600)
        offset = tx.verified_tail_offset(src, rec)
        self.assertEqual(offset, 1151*320)
        self.assertLessEqual(1200*320-offset, 32000)
        self.assertEqual(tx.verified_tail_offset(src, bytes(20000)+src[:1000*320]), 0)

    def test_local_reconnect_once_only_before_transmit(self):
        from unittest.mock import patch
        import radio_tx as tx
        fault = RuntimeError('capture I/O failure')
        with patch.object(tx, '_prepare_once', side_effect=[fault, 'ok']) as check, patch.object(tx.time, 'sleep'):
            self.assertEqual(tx.prepare_turn(None, 'A', lambda: True), 'ok')
            self.assertEqual(check.call_count, 2)
        with patch.object(tx, '_prepare_once', side_effect=fault) as check, patch.object(tx.time, 'sleep'):
            with self.assertRaises(RuntimeError):
                tx.prepare_turn(None, 'A', lambda: True)
            self.assertEqual(check.call_count, 2)
        with patch.object(tx, '_prepare_once', side_effect=fault) as check:
            with self.assertRaises(RuntimeError):
                tx.prepare_turn(None, 'A', lambda: False)
            check.assert_called_once()

    def test_hal_error_burst_only(self):
        import threading
        from radio_tx import watch_capture_errors
        failed = threading.Event()
        error = b"pcm_readi failed with I/O error"
        watch_capture_errors([error]*4, failed, iter([0., 1., 2., 3.]).__next__)
        self.assertFalse(failed.is_set())
        watch_capture_errors([b'other']*10+[error]*3, failed)
        self.assertFalse(failed.is_set())
        watch_capture_errors([error]*4, failed, iter([0., .11, .22, .33]).__next__)
        self.assertTrue(failed.is_set())

    def test_reopen_failure_after_read_error(self):
        import threading
        from radio_tx import watch_capture_errors
        failed = threading.Event()
        suffix = b" for nChannels=1 sampleRateHz=8000 period_count=2 period_size=80 isOut=0"
        errors = [msg + suffix for msg in (b"pcm_open failed",
                  b"pcm_open returned nullptr", b"pcm_prepare failed")]
        watch_capture_errors([e.replace(b"isOut=0", b"isOut=1") for e in errors]*3 +
                             [e.replace(b"8000", b"48000") for e in errors]*3, failed)
        self.assertFalse(failed.is_set())
        watch_capture_errors(errors, failed)
        self.assertFalse(failed.is_set())
        watch_capture_errors([b"pcm_readi failed with I/O error"] + errors,
                             failed, iter([0., .005, .015, .035]).__next__)
        self.assertTrue(failed.is_set())

    def test_ready(self):
        edges = []
        states = iter([False, False, True, True])
        hold(edges.append, lambda:next(states), lambda:edges.append('audio'), lambda:True)
        self.assertEqual(edges, [200,'audio',0])

    def test_capture_must_stay_active(self):
        edges = []
        states = iter([False, True, False])
        with self.assertRaises(RuntimeError):
            hold(edges.append, lambda:next(states), self.fail, lambda:True)
        self.assertEqual(edges, [200, 0])

    def test_cancel_during_warmup(self):
        edges = []
        valid = iter([True, True, True, False])
        with self.assertRaisesRegex(RuntimeError, 'stopped'):
            hold(edges.append, lambda:bool(edges), self.fail, lambda:next(valid))
        self.assertEqual(edges, [200, 0])

    def test_timeout_and_cancel(self):
        edges = []
        with self.assertRaises(RuntimeError):
            hold(edges.append,lambda:False,self.fail,lambda:True,timeout=0)
        self.assertEqual(edges, [200,0])
        with self.assertRaises(RuntimeError):
            hold(self.fail,lambda:True,self.fail,lambda:True)

    def test_release_on_error(self):
        edges = []
        with self.assertRaises(ZeroDivisionError):
            hold(edges.append,lambda:bool(edges),lambda:1/0,lambda:True)
        self.assertEqual(edges,[200,0])

    def test_diagnostics_distinguish_cancel_before_press_after_press_and_during_injection(self):
        from radio_tx import TxStage, TxTrace
        from unittest.mock import patch
        trace = TxTrace(lambda: None)
        with self.assertRaises(RuntimeError) as busy:
            hold(self.fail, lambda:True, self.fail, lambda:True, trace=trace)
        self.assertEqual(trace.stage, TxStage.BEFORE_PRESS)
        self.assertIn('未请求按键', trace.failure(busy.exception))
        self.assertFalse(trace.release_requested)

        trace = TxTrace(lambda: 'same_group_new_press')
        edges = []
        checks = iter([True, True, True, False])
        with self.assertRaises(RuntimeError) as stopped:
            hold(edges.append, lambda:bool(edges), self.fail, lambda:next(checks), trace=trace)
        self.assertEqual(trace.stage, TxStage.WARMUP)
        self.assertEqual(edges, [200,0])
        message = trace.failure(stopped.exception)
        self.assertIn('不能确认是本机回显', message)
        self.assertIn('未开始注入回复语音', message)
        self.assertIn('松键请求已应答', message)

        trace = TxTrace(lambda: 'sensitive-session-id')
        edges = []
        def failed_audio():
            raise RuntimeError('sensitive-reply-text-or-file')
        with patch('radio_tx.CAPTURE_WARMUP',0):
            with self.assertRaises(RuntimeError) as failed:
                hold(edges.append, lambda:bool(edges), failed_audio, lambda:True, trace=trace)
        self.assertEqual(trace.stage, TxStage.INJECT)
        self.assertEqual(edges, [200,0])
        message = trace.failure(failed.exception)
        self.assertIn('已请求注入回复，接收未确认', message)
        self.assertNotIn('sensitive', message)

    def test_diagnostics_do_not_interfere_with_release_or_mask_the_unknown_key_state(self):
        from radio_tx import TxTrace
        trace = TxTrace(lambda: (_ for _ in ()).throw(ValueError('sensitive-diagnostics')))
        edges = []
        def unknown_key(pressure):
            edges.append(pressure)
            if pressure == 200: raise TimeoutError('private-device-label')
        with self.assertRaises(TimeoutError) as failed:
            hold(unknown_key, lambda:False, self.fail, lambda:True, trace=trace)
        self.assertEqual(edges, [200,0])
        self.assertFalse(trace.press_ack)
        message = trace.failure(failed.exception)
        self.assertIn('按键请求已发出，未确认', message)
        self.assertIn('松键请求已应答', message)
        self.assertNotIn('private', message)
        self.assertNotIn('sensitive', message)

    def test_group(self):
        xml = b'<hierarchy><node resource-id="com.ifengyu.intercom:id/title" text="A"/><node resource-id="com.ifengyu.intercom:id/ll_hold_on_to_speak" enabled="true" bounds="[10,20][50,60]"/></hierarchy>'
        self.assertEqual(button(xml,'A'),(30,40))
        with self.assertRaises(ValueError):
            button(xml,'B')
        receiving = xml.replace(b'true', b'false')
        self.assertEqual(button(receiving,'A',local_check=True),(30,40))
        with self.assertRaises(ValueError):
            button(receiving,'A')
        with self.assertRaises(ValueError):
            button(receiving,'B',local_check=True)

    def test_single_vm_audio_guard(self):
        from radio_tx import isolated_music
        data = (b'- STREAM_MUSIC:\n   Muted: false\n   Current: 2 (speaker): 0, 40000000 (default): 5\n'
                b'   Devices: remote_submix(8000)\n- STREAM_ALARM:\n   Muted: true\n')
        self.assertTrue(isolated_music(data))
        for unsafe in (data.replace(b': 0,', b': 1,'), data.replace(b'8000)', b'8000), speaker(2)'),
                       data.replace(b'remote_submix(8000)', b'speaker(2)'), b''):
            self.assertFalse(isolated_music(unsafe))

    def test_stream_single_reader(self):
        from concurrent.futures import ThreadPoolExecutor
        from radio_tx import stream_packets
        import threading
        from unittest.mock import Mock
        owner = threading.get_ident()
        packets, polls = [], []
        def valid():
            polls.append(threading.get_ident())
            return True
        with ThreadPoolExecutor(1) as pool:
            inject = Mock()
            inject.future.side_effect = lambda it,timeout: pool.submit(packets.extend,it)
            stream_packets(inject, bytes(640), bytes, valid)
        self.assertEqual(packets,[bytes(320)]*2)
        self.assertEqual(set(polls),{owner})

    def test_stream_keeps_prefill_order_and_logs_pacing_stats(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import redirect_stdout
        import io
        from radio_tx import stream_packets
        from unittest.mock import Mock
        payload = b''.join(bytes([i % 256]) * 320 for i in range(50))  # 1.0 s (16000 bytes)
        packets = []
        buf = io.StringIO()
        with ThreadPoolExecutor(1) as pool, redirect_stdout(buf):
            inject = Mock()
            inject.future.side_effect = lambda it, timeout: pool.submit(packets.extend, it)
            stream_packets(inject, payload, lambda chunk: chunk, lambda: True)
        self.assertEqual(b''.join(packets), payload)
        out = buf.getvalue()
        self.assertIn('发包节拍：50 包', out)
        self.assertIn('最大间隔', out)
        self.assertIn('>35ms', out)

    def test_exact_prefill_and_long_segment_clock_margin(self):
        from unittest.mock import Mock, patch
        from radio_tx import stream_packets
        for count in (1070, 651, 551, 1090, 621, 610, 1081, 1156):
            clock = Mock()
            clock.now = 0.0
            clock.monotonic.side_effect = lambda: clock.now
            event = Mock()
            event.is_set.return_value = False
            event.wait.side_effect = lambda delay: setattr(clock, 'now', clock.now + delay)
            inject = Mock()
            sent = []

            def consume(packets, timeout):
                sent.extend(clock.now for _ in packets)
                return Mock(done=lambda: True)

            inject.future.side_effect = consume
            with patch('radio_tx.time', clock), patch('radio_tx.threading.Event', return_value=event), patch('builtins.print'):
                stream_packets(inject, bytes(count * 320), bytes, lambda: True)
            self.assertEqual(len(sent), count)
            self.assertEqual(sent[:8], [0.0] * 8)
            for i in range(8, count):
                self.assertAlmostEqual(sent[i] - sent[i-1], .0200)
                # 300ms ring: nominal 20ms pacing avoids ring overflow at 0% drift
                # and stays safely above underrun across measured ~0.56% CommVM drift.
                self.assertGreater(i * .020 - sent[i] * 1.006, 0.0)
                self.assertLess((i + 1) * .020 - sent[i], .280)

    def test_capture_guard(self):
        import numpy as np
        from radio_tx import verify_capture
        rng = np.random.default_rng(5588)
        ref = rng.normal(size=(220,160))*rng.uniform(1000,7000,(220,1))
        x = ref.astype('<i2').tobytes()
        def record(samples):
            return bytes(8100+40*320)+samples.astype('<i2').tobytes()+bytes(40*320)
        self.assertGreater(verify_capture(x,record(ref)),.99)
        weak = ref.copy()
        weak[:10] = 0
        cut_tail = ref.copy()
        cut_tail[-10:] = 0
        report = {}
        verify_capture(x, record(ref), report)
        self.assertGreater(report['tail_ratio'], .99)
        for bad in (b'', bytes(104100), record(weak), record(cut_tail), record(ref[::-1]), record(ref*.01)):
            with self.assertRaises(ValueError):
                verify_capture(x,bad)

    def test_no_press_when_probe_fails(self):
        import sys
        from unittest.mock import patch, MagicMock
        import radio_tx
        modules = {name:MagicMock() for name in ('grpc','emulator_controller_pb2','emulator_controller_pb2_grpc')}
        replies = [b'CommVM', b'', b'', b'com.ifengyu.intercom.ui.talk.TalkActivity', b'']
        with patch.object(radio_tx,"capture_guard"), patch.dict(sys.modules,modules), patch.object(radio_tx.subprocess,'check_output',side_effect=replies), \
                patch.object(radio_tx,'button',return_value=(12,34)), patch.object(radio_tx,'isolated_music',return_value=True), \
                patch.object(radio_tx,'preflight',side_effect=ValueError('silent probe')), patch.object(radio_tx,'hold') as hold:
            with self.assertRaisesRegex(ValueError,'silent probe'):
                radio_tx.transmit(MagicMock(),'A',bytes(1600),lambda:True)
            hold.assert_not_called()

    def test_prepared_turn_is_scoped_and_expires(self):
        from unittest.mock import patch, MagicMock
        import radio_tx as tx
        import time
        valid = lambda: True
        rt = MagicMock()
        adb = MagicMock(return_value=b'com.ifengyu.intercom.ui.talk.TalkActivity')
        with patch.object(tx,'transport') as transport, patch.object(tx,'button',return_value=(10,20)), \
                patch.object(tx,'isolated_music',return_value=True), patch.object(tx,'wait_capture_release') as released, \
                patch.object(tx,'hold') as hold, \
                patch.object(tx,'preflight') as probe, patch.object(tx,'new_clip',side_effect=ValueError):
            transport.return_value.__enter__.return_value = (None,None,adb,None,None,None,None)
            ticket = (rt,'A',valid,(10,20),time.monotonic())
            with self.assertRaises(RuntimeError):
                tx.transmit(rt,'A',bytes(1600),lambda:True,prepared=ticket)
            hold.assert_not_called()
            tx.transmit(rt,'A',bytes(1600),valid,prepared=ticket)
            probe.assert_not_called()
            released.assert_called_once()
            hold.assert_called_once()
            expired = ticket[:-1]+(time.monotonic()-(tx.PREPARED_TTL+1),)
            tx.transmit(rt,'A',bytes(1600),valid,prepared=expired)
            probe.assert_called_once()
            self.assertEqual(hold.call_count,2)

    def test_local_probe_keeps_full_reference_inside_recording_window(self):
        import radio_tx as tx
        pcm = b'x' * 72160
        local = tx.padded_audio(pcm, local_capture=True)
        self.assertEqual(len(local) % 320, 0)
        self.assertEqual(local[6400:6400+len(pcm)], pcm)
        self.assertLess(tx.CAPTURE_WARMUP + .15 + len(local)/16000 + .18, 5.8)
        live = bytes(12800)+pcm+bytes(4800)
        self.assertEqual(tx.padded_audio(pcm), live + bytes(-len(live)%320))

    def test_capture_release_guard(self):
        from unittest.mock import Mock, patch
        import radio_tx as tx
        idle = b'Output thread x\n  Sample rate: 48000 Hz\nInput thread scrcpy\n  Sample rate: 48000 Hz\n'
        busy = idle + b'Input thread probe\n  Sample rate: 8000 Hz\n'
        self.assertTrue(tx.capture_released(idle + b'Historical Thread Log\n' + busy))
        self.assertFalse(tx.capture_released(busy))
        self.assertFalse(tx.capture_released(b''))
        self.assertFalse(tx.capture_released(idle+b'Input thread unknown\n'))
        adb = Mock(side_effect=[busy, idle])
        with patch.object(tx.time, 'sleep'):
            tx.wait_capture_release(adb, lambda: True)
        self.assertEqual(adb.call_count, 2)
        with self.assertRaises(RuntimeError):
            tx.wait_capture_release(adb, lambda: False)

    def test_early_probe_cannot_consume_app_ack(self):
        import hashlib
        import subprocess
        from unittest.mock import MagicMock, patch
        import radio_tx as tx
        profile = MagicMock()
        ref = bytes(1600)
        (profile.resolve().parent/'test-minus3.pcm').read_bytes.return_value = ref
        with patch.object(tx,'REFERENCE_SHA',hashlib.sha256(ref).hexdigest()), \
                patch.object(tx.subprocess,'Popen') as launch, patch.object(tx.time,'sleep'):
            proc = launch.return_value.__enter__.return_value
            proc.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, 'probe unavailable'):
                def adb(*args):
                    return tx.PROBE_SHA if 'sha256sum' in args else b'Output thread x'
                tx.preflight(profile, ['adb'], adb, self.fail, lambda:True)
            self.assertEqual(launch.call_args.kwargs['stdin'], subprocess.DEVNULL)

    def test_needs_chunk_retry_only_on_severe_capture_drop(self):
        import radio_tx
        self.assertTrue(radio_tx.needs_chunk_retry('小米录音近静音'))
        self.assertTrue(radio_tx.needs_chunk_retry(
            '小米录音与原句匹配不足（相关系数 0.424，首 2.08/尾 0.00/增益 0.87，录 12.90s/原 10.86s，有声 0.78-1.70s）'
        ))
        self.assertFalse(radio_tx.needs_chunk_retry(
            '小米录音与原句匹配不足（相关系数 0.783，首 0.02/尾 0.99/增益 1.77，录 9.46s/原 7.60s）'
        ))
        self.assertFalse(radio_tx.needs_chunk_retry(
            '小米录音与原句匹配不足（相关系数 0.586，首 1.27/尾 1.00/增益 1.90，录 29.88s/原 27.86s，有声 1.00-28.20s，内部最长静音 0.30s）'
        ))
        self.assertFalse(radio_tx.needs_chunk_retry(
            '小米录音匹配原句（相关系数 0.927，录 10.04s/原 8.04s，有声 0.74-8.16s）'
        ))
        self.assertTrue(radio_tx.needs_chunk_retry(
            '小米录音与原句匹配不足（相关系数 0.120，首 1.10/尾 0.00/增益 0.40，录 27.14s/原 26.00s，有声 0.58-1.02s）'
        ))
        self.assertFalse(radio_tx.needs_chunk_retry(
            '小米录音与原句匹配不足（相关系数 0.531，首 0.99/尾 0.95/增益 1.90，录 27.32s/原 25.65s，有声 0.58-25.60s，内部最长静音 0.12s）'
        ))
        self.assertFalse(radio_tx.needs_chunk_retry(None))

    def test_hold_records_last_release_at_for_cooldown_overlap(self):
        import radio_tx as tx
        trace = tx.TxTrace(source_loss=lambda: None)
        self.assertEqual(trace.last_release_at, 0.0)
        original = tx.LIVE_CAPTURE_WARMUP
        tx.LIVE_CAPTURE_WARMUP = 0.0
        try:
            events = []
            tx.hold(lambda p: events.append(p), lambda: len(events) > 0, lambda: None, lambda: True, trace=trace)
        finally:
            tx.LIVE_CAPTURE_WARMUP = original
        self.assertGreater(trace.last_release_at, 0.0)

    def test_compensate_pcm_and_env_bounds(self):
        import os
        from unittest.mock import patch
        import numpy as np
        import radio_tx as tx
        pcm = (np.sin(np.arange(8000) * 2 * np.pi * 440 / 8000) * 10000).astype('<i2').tobytes()
        self.assertEqual(tx.compensate_pcm(pcm, 0), pcm)
        comp = tx.compensate_pcm(pcm, 5550)
        self.assertEqual(len(comp) % 2, 0)
        self.assertLess(len(comp), len(pcm))
        for bad in (10001, -10001, True, 1.5):
            with self.assertRaises(ValueError):
                tx.compensate_pcm(pcm, bad)
        with patch.dict(os.environ, {'COMMVM_INPUT_PPM': ''}, clear=False):
            self.assertEqual(tx._configured_input_ppm(), tx.DEFAULT_INPUT_PPM)
        with patch.dict(os.environ, {'COMMVM_INPUT_PPM': '0'}, clear=False):
            self.assertEqual(tx._configured_input_ppm(), 0)
        with patch.dict(os.environ, {'COMMVM_INPUT_PPM': '5550'}, clear=False):
            self.assertEqual(tx._configured_input_ppm(), 5550)
        with patch.dict(os.environ, {'COMMVM_INPUT_PPM': '99999'}, clear=False):
            self.assertEqual(tx._configured_input_ppm(), 0)

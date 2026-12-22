from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from commvm.live_reply import Bridge, digest, follow, load_bridge


def events(text='完成'):
    def event(kind, **kw):
        return dict(type='event_msg',payload=dict(type=kind,turn_id='a',**kw))
    def msg(role, text, phase=None):
        kind = 'input_text' if role=='user' else 'output_text'
        return dict(type='response_item',payload=dict(type='message',role=role,phase=phase,
                    content=[dict(text=text,type=kind)]))
    return [event('task_started'),msg('user','测试'),msg('assistant','稍等','commentary'),
            msg('assistant',text,'final_answer'),event('task_complete',last_agent_message=text)]


C = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'


def session_meta(chat):
    return json.dumps(dict(type='session_meta', payload=dict(id=chat)))+'\n'


def native_rows(rows, at=None):
    timestamp = datetime.fromtimestamp(at if at is not None else time.time(), timezone.utc)
    stamp = timestamp.isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    for row in rows:
        row = dict(row, timestamp=stamp, payload=dict(row['payload']))
        p = row['payload']
        if p.get('type') in ('task_started', 'task_complete'):
            p['root_turn_id'] = p['turn_id']
        if p.get('type') == 'task_started':
            p['turn_attribution'] = dict(turn_id=p['turn_id'], root_turn_id=p['turn_id'],
                                         turn_trigger='composer', parent_turn_id=None)
        yield row


def codex_ack(nonce, text='测试', at=None):
    sent_at = at if at is not None else time.time()
    return f'codex:{nonce}:{int(sent_at*1000)}:{digest(text)}'


class LiveTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        probe = patch('commvm.live_reply.prepare_turn')
        self.probe = probe.start()
        self.addCleanup(probe.stop)
        self.rt = Path(d.name)
        self.path = self.rt/'chat.jsonl'
        self.path.write_text(session_meta(C))
        self.plan = dict(enabled=True,live=True,persistentReplies=True,voice='Tingting',limit=100,rate=180,
                         groups={'codex':'A'},chat=C)
        self.stop = threading.Event()
        self.monitor = Mock()
        self.bridge = Bridge(self.rt,self.stop,self.monitor,self.plan)
        self.addCleanup(self.bridge.close)

    def arm(self):
        with patch('commvm.live_reply.rollout', return_value=self.path):
            self.bridge.begin('A', ('A','sid',0))
            self.nonce = self.bridge.pending.nonce
            self.bridge.prepare(f'{self.nonce}:{C}')
        self.sent_at = time.time()

    def test_matching(self):
        self.assertEqual(follow(events(),digest('测试')),'完成')
        self.assertIsNone(follow(events(),digest('其他')))

    def test_inline_reply_duplicate_and_late_completion(self):
        import base64
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def blocked(*args):
            entered.set()
            release.wait(3)
            return [bytes(3200)]
        epoch = self.bridge.generation
        valid = lambda: self.bridge.generation == epoch
        probe = Mock()
        self.bridge.inline_dot = ('nonce', epoch, valid, probe, 'A', set())
        msg = 'CODEX_DOT_REPLY:nonce:' + base64.b64encode('重复测试'.encode()).decode()
        with patch('commvm.live_reply._bounded_dot_pcm', side_effect=blocked) as synth:
            self.bridge.inline_dot_reply(msg, 'B')
            self.bridge.inline_dot_reply(msg.replace('nonce', 'older'), 'A')
            synth.assert_not_called()
            self.bridge.inline_dot_reply(msg, 'A')
            self.assertTrue(entered.wait(1))
            worker = self.bridge.worker
            self.bridge.inline_dot_reply(msg, 'A')
            self.assertIs(self.bridge.worker, worker)
            self.bridge.cancel()
            release.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertIsNone(self.bridge.ready)
            synth.assert_called_once()
            probe.result.assert_not_called()

    def test_inline_out_of_order_and_failure(self):
        import base64
        for fail in ('', 'render', 'transmit'):
            self.bridge.cancel()
            self.bridge.until = 0
            epoch = self.bridge.generation
            self.bridge.group = 'A'
            self.bridge.inline_dot = ('n', epoch, lambda: True, Mock(), 'A', set())
            entered, release = threading.Event(), threading.Event()
            def synth(text, *args):
                if text == 'a':
                    entered.set()
                    release.wait(2)
                    if fail == 'render':
                        raise RuntimeError('failed')
                return [text.encode()*320]
            def enqueue(text):
                data = base64.b64encode(text.encode()).decode()
                self.bridge.inline_dot_reply('CODEX_DOT_REPLY:n:' + data, 'A')
                return self.bridge.worker
            with patch('commvm.live_reply._bounded_dot_pcm', side_effect=synth), \
                    patch('commvm.live_reply.transmit', return_value=None) as tx:
                first = enqueue('a')
                self.assertTrue(entered.wait(1))
                enqueue('b').join(1)
                self.assertFalse(self.bridge.busy('A'))
                release.set()
                first.join(1)
                if fail == 'transmit':
                    tx.side_effect = RuntimeError('failed')
                if self.bridge.busy('A'):
                    self.bridge.worker.join(1)
                self.bridge.until = 0
                if self.bridge.busy('A'):
                    self.bridge.worker.join(1)
                expected = {'': [b'a', b'b'], 'render': [], 'transmit': [b'a']}
                self.assertEqual([c.args[2][:1] for c in tx.call_args_list], expected[fail])

    def test_parallel_synthesis_preserves_order(self):
        from commvm.live_reply import _parallel_batches
        barrier = threading.Barrier(3)
        def synth(text, plan, valid):
            if text != 'd':
                barrier.wait(timeout=2)
            return [text.encode()]
        with patch('commvm.live_reply._bounded_dot_pcm', side_effect=synth):
            self.assertEqual(_parallel_batches(list('abcd'), {}, lambda: True),
                             [b'a', b'b', b'c', b'd'])

    def test_pack_whole_reply_across_synthesis_boundaries(self):
        from commvm.live_reply import _pack_dot_pcm
        durations = [1186, 1166, 1227, 1266, 1286, 1287, 1954, 1989]
        # Synthetic speech with a 160 ms pause every two seconds.
        parts = []
        for i, duration in enumerate(durations):
            phrase = bytes([i, 32]) * (184*80) + bytes(16*160)
            parts.append((phrase*10)[:duration*160])
        packed = _pack_dot_pcm(parts)
        self.assertEqual(len(packed), 3)
        self.assertTrue(all(len(p) > 40*16000 for p in packed[:-1]))
        self.assertEqual(b''.join(packed), b''.join(parts))
        self.assertTrue(all(len(p) <= 42*16000 for p in packed))
        for left, right in zip(packed, packed[1:]):
            self.assertEqual(left[-960:] + right[:960], bytes(1920))

    def test_pack_preserves_speech_without_quiet_cuts(self):
        from commvm.live_reply import _pack_dot_pcm
        sound = b'\x00\x80' * 8000
        parts = [sound*23, sound*23, sound*23]
        self.assertEqual(_pack_dot_pcm(parts), parts)
        self.assertEqual(_pack_dot_pcm([sound*20, sound*22]), [sound*42])

    def test_news_audio_duration_and_lossless_pause_split(self):
        from commvm.live_reply import _bounded_dot_pcm
        sound = b'\x10\x27' * 8000
        original = sound*24 + bytes(3200) + sound*23
        with patch('commvm.live_reply._synth_pcm', return_value=original) as synth:
            chunks = _bounded_dot_pcm('新闻', self.plan, lambda: True)
            self.assertEqual(len(chunks), 2)
            self.assertEqual(b''.join(chunks), original)
            self.assertLessEqual(max(map(len, chunks)), 42*16000)
            synth.assert_called_once()
        with patch('commvm.live_reply._synth_pcm', side_effect=[sound*47, sound*23, sound*24]) as synth:
            chunks = _bounded_dot_pcm('第一句。第二句。', self.plan, lambda: True)
            self.assertEqual([c.args[0] for c in synth.call_args_list][1:], ['第一句。', '第二句。'])
            self.assertEqual(chunks, [sound*23, sound*24])

    def test_resume_only_verified_tail_once(self):
        self.bridge.group = 'A'
        check = Mock(can_resume=True)
        audio = bytes(240000)+b'x'*64000
        self.bridge.ready = (lambda: True, check, audio, None)
        def fail(*args, **kwargs):
            trace = kwargs['trace']
            trace.audio_requested = trace.release_ack = True
            trace.resume_offset = 240000 if args[2] == audio else 32000
            raise RuntimeError('capture I/O failure')
        with patch('commvm.live_reply.transmit', side_effect=fail) as tx, patch(
                'commvm.live_reply.prepare_turn', return_value='checked') as probe:
            self.assertTrue(self.bridge.busy('A'))
            self.bridge.worker.join(3)
            self.assertEqual([c.args[2] for c in tx.call_args_list], [audio, audio[240000:]])
            probe.assert_called_once()
            self.assertEqual(check.call_count, 3)

    def test_short_capture_failure_does_not_repeat(self):
        self.bridge.group = 'A'
        self.bridge.ready = (lambda: True, lambda: None, bytes(1443*160), None)
        failure = '小米录音与原句匹配不足（相关系数 0.314，首 0.54/尾 0.00）'
        with patch('commvm.live_reply.transmit', return_value=failure) as tx:
            self.assertTrue(self.bridge.busy('A'))
            self.bridge.worker.join(3)
            tx.assert_called_once()

    def test_long_capture_failure_never_replays_or_continues(self):
        self.bridge.group = 'A'
        audio = bytes(42*16000)
        self.bridge.ready = (lambda: True, lambda: None, [audio, b'b'], None)
        with patch('commvm.live_reply.controller'), patch(
                'commvm.live_reply.transmit', return_value='小米录音近静音') as tx:
            self.assertTrue(self.bridge.busy('A'))
            self.bridge.worker.join(2)
            tx.assert_called_once()
            self.assertIs(tx.call_args.args[2], audio)

    def test_two_segments_one_connection_and_no_duplicate_cooldown(self):
        self.bridge.group = 'A'
        self.bridge.ready = (lambda: True, lambda: None, [b'a', b'b'], None)
        def send(*args, **kwargs):
            kwargs['trace'].last_release_at = time.monotonic() - 1.6
            return '小米录音与原句匹配不足（相关系数 0.779，首 1.03/尾 1.08）'
        with patch('commvm.live_reply.controller') as conn, patch('commvm.live_reply.transmit', side_effect=send) as tx, patch('commvm.live_reply.time.sleep') as sleep:
            self.assertTrue(self.bridge.busy('A'))
            self.bridge.worker.join(2)
            self.assertEqual([c.args[2] for c in tx.call_args_list], [b'a', b'b'])
            self.assertTrue(tx.call_args.kwargs['continuation'])
            conn.assert_called_once()
            self.assertIs(tx.call_args_list[0].kwargs['connection'], tx.call_args.kwargs['connection'])
            sleep.assert_not_called()
            conn.return_value.__exit__.assert_called_once()

    def test_second_segment_rpc_failure_is_scoped_and_not_replayed(self):
        from commvm.radio_tx import TxStage
        class BrokenCall(Exception):
            def code(self):
                return type('Code', (), {'name': 'DEADLINE_EXCEEDED'})
        self.bridge.group = 'A'
        self.bridge.ready = (lambda: True, lambda: None, [b'a', b'b', b'c'], None)
        def send(*args, **kwargs):
            trace = kwargs['trace']
            if args[2] == b'a':
                trace.last_release_at = time.monotonic() - 2
                return '正常'
            trace.stage = TxStage.INJECT
            trace.audio_requested = True
            raise BrokenCall('private details')
        with patch('commvm.live_reply.controller') as conn, patch('commvm.live_reply.transmit', side_effect=send) as tx, patch('builtins.print') as log:
            self.assertTrue(self.bridge.busy('A'))
            self.bridge.worker.join(2)
            self.assertEqual([c.args[2] for c in tx.call_args_list], [b'a', b'b'])
            line = log.call_args.args[0]
            self.assertIn('第 2/3 段', line)
            self.assertIn('DEADLINE_EXCEEDED', line)
            self.assertIn('注入', line)
            self.assertNotIn('private details', line)
            conn.return_value.__exit__.assert_called_once()

    def test_matching_invalid_events(self):
        for rows in (events()[:-1],events()[:2]+events(),events()[:3]+events()[4:]):
            self.assertIsNone(follow(rows,digest('测试')))
        rows = events()
        rows[-1]['payload']['turn_id']='b'
        self.assertIsNone(follow(rows,digest('测试')))

    def test_in_progress_turn_is_not_a_new_request(self):
        with patch('builtins.print') as log:
            self.assertIsNone(follow(events()[1:], digest('测试')))
            self.assertIn('未见新一轮', log.call_args.args[0])

    def test_probe_and_render_overlap_without_early_send(self):
        entered, release = threading.Event(), threading.Event()
        def probe(*args):
            entered.set()
            release.wait(3)
            return 'checked'
        self.probe.side_effect = probe
        self.arm()
        self.assertTrue(entered.wait(1))
        with self.path.open('a') as f:
            for row in native_rows(events(), self.sent_at):
                print(json.dumps(row),file=f)
        rendered = threading.Event()
        def render(*args):
            rendered.set()
            return b'\x10\x27'*1600
        with patch('commvm.live_reply.render',side_effect=render):
            self.bridge.submitted(codex_ack(getattr(self, 'nonce', ''), at=getattr(self, 'sent_at', None)))
            self.assertTrue(rendered.wait(1))
            self.assertFalse(self.bridge.busy('A'))
            release.set()
            self.bridge.worker.join(2)
        self.assertEqual(self.bridge.ready[-1], 'checked')

    def test_unrelated_press_does_not_probe(self):
        self.bridge.begin('B',('B','sid',0))
        self.bridge.begin('A',None)
        self.probe.assert_not_called()

    def test_unmatched_text_cannot_send(self):
        self.arm()
        with self.path.open('a') as f:
            for row in native_rows(events(), self.sent_at):
                print(json.dumps(row),file=f)
        self.bridge.submitted(codex_ack(self.nonce, '其他', self.sent_at))
        self.bridge.worker.join(1)
        self.assertFalse(self.bridge.busy('A'))

    def test_failed_probe_never_queues(self):
        self.probe.side_effect = ValueError('silent probe')
        self.prepare(ready=False)
        self.assertFalse(self.bridge.busy('A'))

    def test_config_pin(self):
        data = json.dumps(self.plan).encode()
        (self.rt/'reply-plan.json').write_bytes(data)
        self.assertIsNone(load_bridge(self.rt,self.stop,self.monitor,'bad'))
        self.assertIsNotNone(load_bridge(self.rt,self.stop,self.monitor,hashlib.sha256(data).hexdigest()))

    def prepare(self, ready=True):
        self.arm()
        with self.path.open('a') as f:
            for row in native_rows(events(), self.sent_at):
                print(json.dumps(row),file=f)
        with patch('commvm.live_reply.render',return_value=b'\x10\x27'*1600):
            self.bridge.submitted(codex_ack(getattr(self, 'nonce', ''), at=getattr(self, 'sent_at', None)))
            self.bridge.worker.join(2)
        self.assertEqual(self.bridge.ready is not None, ready)

    def test_cancel_before_send(self):
        self.prepare()
        self.monitor.reply_current.return_value=False
        self.assertFalse(self.bridge.busy('A'))
        self.assertIsNone(self.bridge.ready)

    def test_cancel_after_switch(self):
        self.prepare()
        self.assertFalse(self.bridge.busy('B'))
        self.assertFalse(self.bridge.busy('A'))

    def test_half_duplex(self):
        self.prepare()
        entered = threading.Event()
        def mock_send(rt,group,pcm,valid,*,prepared):
            self.assertIs(prepared, self.probe.return_value)
            self.assertEqual(group,'A')
            self.assertTrue(valid())
            self.assertEqual(int.from_bytes(pcm[:2],'little'),7079)
            entered.set()
            self.stop.wait(1)
        with patch('commvm.live_reply.transmit',side_effect=mock_send) as send:
            self.assertTrue(self.bridge.busy('A'))
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.bridge.busy('A'))
            self.stop.set()
            self.bridge.worker.join(1)
            self.assertTrue(self.bridge.busy('A'))
            self.assertFalse(send.call_args.args[-1]())
            send.assert_called_once()

    def test_legacy_markers_do_not_block_later_turns(self):
        (self.rt/'reply-once').touch()
        (self.rt/'reply-once.used').touch()
        with patch('commvm.live_reply.transmit',side_effect=[TimeoutError, None, None]) as send:
            for count in range(1,4):
                self.prepare()
                self.bridge.busy('A')
                self.bridge.worker.join(2)
                self.assertEqual(send.call_count,count)
                self.bridge.until = 0
                self.bridge.busy('A')
                self.assertEqual(send.call_count,count)

    def test_old_or_disabled_settings_cannot_arm(self):
        for key in ('persistentReplies','enabled','live'):
            plan = self.plan.copy()
            if key == 'persistentReplies':
                del plan[key]
            else:
                plan[key] = False
            data = json.dumps(plan).encode()
            (self.rt/'reply-plan.json').write_bytes(data)
            self.assertIsNone(load_bridge(self.rt,self.stop,self.monitor,hashlib.sha256(data).hexdigest()))

    def test_stop_after_render(self):
        self.prepare()
        self.stop.set()
        self.assertFalse(self.bridge.busy('A'))

    def test_missing_press(self):
        self.bridge.begin('A',None)
        self.bridge.submitted(codex_ack(getattr(self, 'nonce', ''), at=getattr(self, 'sent_at', None)))
        self.assertIsNone(self.bridge.worker)

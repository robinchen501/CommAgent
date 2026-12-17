"""Use the real group monitor and App pipe. Only mock synthesis, probes and TX."""
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ptt_android_live as live
from commvm.manual_dot import ManualDotBridge, encoded, group_name


class ManualDotTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.monitor = live.GroupFollowMonitor(strict_manual=True)
        self.monitor._thread = Mock(is_alive=Mock(return_value=True))
        self.monitor._is_known_target = lambda name: name == 'A'
        self.bridge = ManualDotBridge(Path('/no-device-test'), self.stop, self.monitor, 'A')
        self.log = self.replace('builtins.print')
        self.render = self.replace('commvm.manual_dot.render', return_value=b'\x10\x27'*1600)
        self.probe = self.replace('commvm.manual_dot.prepare_turn', return_value='checked')
        self.tx = self.replace('commvm.live_reply.transmit')
        self.addCleanup(self.bridge.close)

    def replace(self, name, **kwargs):
        p = patch(name, **kwargs)
        fake = p.start()
        self.addCleanup(p.stop)
        return fake

    def logcat(self, *lines):
        self.monitor._proc = Mock(stdout=lines)
        self.monitor._run()

    @staticmethod
    def speak(group, sid):
        return f"onSpeakEvent :SpeakEvent{{_groupName='{group}', sid={sid}, _speakType=MEMBER_STARTED"

    def begin(self, sid=101, group='A'):
        self.monitor.set_active_group(group)
        self.logcat(self.speak(group, sid))
        self.monitor.pop_switch_request(group)
        self.bridge.begin(group, self.monitor.pop_same_group_press(group))
        return self.bridge.review.nonce if self.bridge.review else ''

    def app_line(self, wire, *, capture=False, group='A'):
        read, write = os.pipe()
        with os.fdopen(read) as pipe, patch.object(sys, 'stdin', pipe):
            with os.fdopen(write, 'w') as out:
                out.write(wire+'\n')
            if capture:
                with patch.object(live, 'drain_raw_frames', return_value=[]):
                    return live.wait_for_app_draining(None, None, self.stop, 1., bridge=self.bridge)
            self.bridge.command(live.app_message(0), group)

    def ack(self, nonce):
        self.assertTrue(self.app_line('OK:dot-manual:'+nonce, capture=True))

    def send(self, nonce, text='本轮答复，测试收到。', *, phase='final', group='A'):
        self.app_line(f'DOT_SEND:{nonce}:{phase}:{encoded(text)}', group=group)

    def join_worker(self):
        work = self.bridge.worker
        if work:
            work.join(2)
            self.assertFalse(work.is_alive())

    def test_long_reply_splits_and_transmits_sequentially(self):
        from commvm.manual_dot import split_for_ptt
        long_text = ('第一段测试新闻内容。' * 20) + ('第二段测试新闻内容。' * 20)  # 400 chars
        chunks = split_for_ptt(long_text)
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(len(c) <= 260 and c.endswith('。') for c in chunks))
        nonce = self.begin()
        self.ack(nonce)
        self.send(nonce, text=long_text)
        self.join_worker()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.bridge.until = 0
        self.assertTrue(self.bridge.busy('A'))
        if self.bridge.chunk_worker:
            self.bridge.chunk_worker.join(2)
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.assertEqual(self.tx.call_count, 2)
        self.assertEqual(self.render.call_count, 2)

    def test_inbound_mode_never_synthesizes_or_sends(self):
        self.bridge.close()
        self.bridge = ManualDotBridge(Path('/no-device-test'), self.stop, self.monitor, 'A',
                                      inbound=True, early_check=True)
        self.addCleanup(self.bridge.close)
        nonce = self.begin()
        self.assertTrue(nonce)
        self.ack(nonce)
        self.send(nonce)
        self.assertFalse(self.bridge.busy('A'))
        self.render.assert_not_called()
        self.probe.assert_not_called()
        self.tx.assert_not_called()

    def test_saved_dot_settings_and_return_to_normal(self):
        import tempfile, json, hashlib
        from commvm.live_reply import routes
        with tempfile.TemporaryDirectory() as root:
            self.bridge.rt = Path(root)
            path = Path(root)/'reply-plan.json'
            client = dict(enabled=True, dotMode=True, followActive=True)
            plan = dict(enabled=True, live=True, persistentReplies=True, groups={'codex':'A'},
                        clients={'codex':client}, voice='Tingting', rate=210, limit=25)
            def write():
                data = json.dumps(plan).encode()
                path.write_bytes(data)
                self.bridge.fingerprint = hashlib.sha256(data).hexdigest()
            write()
            self.assertNotIn('A', routes(plan))
            self.bridge.check_sources()
            for sid in (101,102):
                self.bridge.until = 0
                nonce = self.begin(sid)
                self.ack(nonce)
                self.send(nonce)
                self.join_worker()
                self.assertTrue(self.bridge.busy('A'))
                self.join_worker()
            self.assertEqual(self.tx.call_count, 2)
            self.assertEqual(self.render.call_args.args[2], 210)
            self.bridge.until = 0
            nonce = self.begin(103)
            self.ack(nonce)
            path.write_bytes(b'{}')
            self.send(nonce)
            self.join_worker()
            self.assertFalse(self.bridge.busy('A'))
            self.assertEqual(self.tx.call_count, 2)
            for flag in ('enabled', 'dotMode'):
                client[flag] = False
                write()
                with self.assertRaises(ValueError):
                    self.bridge.check_sources()
                client[flag] = True
            client['dotMode'] = False
            self.assertIn('A', routes(plan))

    def test_early_probe_overlaps_reply_but_cannot_send_alone(self):
        self.bridge.early_check = True
        release = threading.Event()
        started = threading.Event()
        def check(*args):
            started.set()
            release.wait(2)
            return 'early'
        self.probe.side_effect = check
        nonce = self.begin()
        self.assertTrue(started.wait(1))
        self.render.assert_not_called()
        self.ack(nonce)
        self.send(nonce)
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()
        release.set()
        self.join_worker()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.probe.assert_called_once()
        self.tx.assert_called_once()
        self.assertEqual(self.tx.call_args.kwargs['prepared'], 'early')
        self.assertIs(self.tx.call_args.args[3], self.probe.call_args.args[2])

    def test_early_probe_failure_no_retry(self):
        self.bridge.early_check = True
        self.probe.side_effect = RuntimeError('probe failed')
        nonce = self.begin()
        self.ack(nonce)
        self.send(nonce)
        self.join_worker()
        self.assertFalse(self.bridge.busy('A'))
        self.probe.assert_called_once()
        self.tx.assert_not_called()

    def test_early_probe_cancelled_before_submission(self):
        self.bridge.early_check = True
        nonce = self.begin()
        turn = self.bridge.review
        turn.probe.result(timeout=2)
        self.bridge.cancel()
        self.assertFalse(turn.valid())
        self.send(nonce)
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()
        self.render.assert_not_called()

    def test_only_explicit_send_uses_same_tx_after_prepare(self):
        nonce = self.begin()
        self.ack(nonce)
        self.assertTrue(self.bridge.review.submitted)
        self.assertFalse(self.bridge.busy('A'))
        self.probe.assert_not_called()
        self.tx.assert_not_called()
        self.render.assert_not_called()

        self.send(nonce, '最终答复，不省略这一句。')
        self.join_worker()
        self.render.assert_called_once_with('最终答复，不省略这一句。', 'Tingting', 180)
        self.probe.assert_called_once()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.tx.assert_called_once()
        self.assertEqual(self.tx.call_args.args[1], 'A')
        self.assertEqual(self.tx.call_args.kwargs['prepared'], 'checked')
        self.assertIs(self.tx.call_args.args[3], self.probe.call_args.args[2])
        self.assertNotIn('不省略这一句', str(self.log.call_args_list))

        self.bridge.until = 0
        self.send(nonce)
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_called_once()

    def test_followup_bubble_plays_after_final_and_rejects_duplicates(self):
        nonce = self.begin(701)
        self.ack(nonce)
        # Followup before final is ignored.
        self.send(nonce, '提前后续', phase='followup')
        self.assertIsNone(self.bridge.worker)
        # Send first bubble (final).
        self.send(nonce, '第一条回复。')
        self.join_worker()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.assertEqual(self.tx.call_count, 1)
        # Duplicate followup with same text is ignored.
        self.bridge.until = 0
        self.send(nonce, '第一条回复。', phase='followup')
        self.assertFalse(self.bridge.busy('A'))
        self.assertEqual(self.tx.call_count, 1)
        # New second bubble (followup) plays cleanly.
        self.send(nonce, '第二条详细结果。', phase='followup')
        self.join_worker()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.assertEqual(self.tx.call_count, 2)
        self.assertEqual(self.render.call_args_list[-1].args[0], '第二条详细结果。')

    def test_proactive_push_requires_opt_in_and_matching_group(self):
        self.monitor.set_active_group('A')
        payload = encoded('该喝水啦，喝几口吧。')
        # Default plan has no dotProactive -> ignored.
        self.bridge.command('DOT_PUSH:' + payload, 'A')
        self.assertIsNone(self.bridge.worker)
        self.tx.assert_not_called()

        # Enable dotProactive in plan.
        self.bridge.plan['clients'] = {'codex': {'enabled': True, 'dotMode': True, 'dotProactive': True}}
        # Wrong group -> ignored.
        self.bridge.command('DOT_PUSH:' + payload, 'B')
        self.assertIsNone(self.bridge.worker)
        self.tx.assert_not_called()

        # Matching group -> synthesizes and transmits cleanly.
        self.bridge.command('DOT_PUSH:' + payload, 'A')
        self.join_worker()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.tx.assert_called_once()
        self.render.assert_called_once_with('该喝水啦，喝几口吧。', 'Tingting', 180)

    def test_no_press_no_submit_wrong_group_or_automatic_fallback(self):
        self.bridge.begin('A', None)
        self.ack('0'*32)
        self.send('0'*32)
        self.assertIsNone(self.bridge.worker)
        self.assertEqual(self.begin(group='B'), '')
        nonce = self.begin(sid=102)
        self.send(nonce)  # Received group speech but PTT text wasn't acknowledged.
        self.assertIsNone(self.bridge.worker)
        nonce2 = self.begin(sid=103)
        self.app_line('OK:codex:'+('a'*64), capture=True)
        self.send(nonce2)
        self.assertIsNone(self.bridge.worker)
        nonce3 = self.begin(sid=104)
        self.ack(nonce3)
        self.send(nonce3, group='B')
        self.assertIsNone(self.bridge.worker)
        self.tx.assert_not_called()

    def test_unconfirmed_progress_and_invalid_text_never_acknowledges_tx(self):
        for n, (phase, words) in enumerate([('progress','进度：处理中'), ('final', '   '),
                                            ('final','新一条\u0000'), ('final','长'*1001)]):
            nonce = self.begin(301+n)
            self.ack(nonce)
            self.send(nonce, words, phase=phase)
            self.assertFalse(self.bridge.busy('A'))
            self.assertIsNone(self.bridge.review)
            self.assertIsNone(self.bridge.worker)
        self.tx.assert_not_called()
        self.render.assert_not_called()

    def test_cancelled_duplicate_or_expired_never_replays(self):
        nonce = self.begin()
        self.ack(nonce)
        self.app_line('DOT_CANCEL:'+nonce)
        self.send(nonce)
        self.assertIsNone(self.bridge.review)
        nonce2 = self.begin(401)
        self.ack(nonce2)
        self.bridge.deadline = time.monotonic()-.1
        self.assertFalse(self.bridge.busy('A'))
        self.send(nonce2)
        self.ack(nonce2)
        self.assertIsNone(self.bridge.review)
        self.tx.assert_not_called()

    def test_actual_or_coalesced_radio_switch_then_back_cancels(self):
        for i, event in enumerate(("GroupHelper onGroupEvent: GroupEvent{group=Group{name='B'}, type=CURRENT",
                                   "GroupHelper onMemberListEvent: MemberList>Group{name='B', member_ingroup=1")):
            nonce = self.begin(201+i)
            self.ack(nonce)
            self.logcat(event, "GroupHelper onGroupEvent: GroupEvent{group=Group{name='A'}, type=CURRENT")
            self.send(nonce)
            self.assertFalse(self.bridge.busy('A'))
            self.assertIsNone(self.bridge.review)
        self.tx.assert_not_called()

    def test_newer_question_and_untrusted_capture_replace_pending(self):
        nonce1 = self.begin(601)
        self.ack(nonce1)
        nonce2 = self.begin(602)
        self.ack(nonce2)
        self.send(nonce1)
        self.assertEqual(self.bridge.review.nonce, nonce2)
        self.bridge.begin('A', None)  # An untrusted level-only capture cannot preserve the old ticket.
        self.send(nonce2)
        self.tx.assert_not_called()

    def test_group_change_between_preview_and_final_transport(self):
        nonce = self.begin()
        self.ack(nonce)
        self.send(nonce)
        self.join_worker()
        self.assertIsNotNone(self.bridge.ready)
        self.logcat(self.speak('B', 109), self.speak('A', 101))
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_preflight_failure_and_future_late_repeat_do_not_transmit(self):
        self.probe.side_effect = ValueError('silent')
        nonce = self.begin()
        self.ack(nonce)
        self.send(nonce)
        self.join_worker()
        self.send(nonce)
        self.assertFalse(self.bridge.busy('A'))
        self.probe.assert_called_once()
        self.tx.assert_not_called()

    def test_muted_new_press_cancels_during_warmup_regardless_of_claimed_identity(self):
        from commvm.radio_tx import hold
        for offset, uid in enumerate(('matches-local-uid', 'real-other-uid', None)):
            with self.subTest(uid=uid):
                self.tx.reset_mock()
                self.log.reset_mock()
                self.monitor.reply_muted = None
                nonce = self.begin(sid=700+offset)
                self.ack(nonce)
                # Private App-control frames legitimately contain the nonce; the
                # human-readable transport error must not.
                self.log.reset_mock()
                self.send(nonce)
                self.join_worker()
                sent = []
                self.monitor.reply_muted = 'A'

                def fake_tx(rt, group, pcm, valid, *, prepared, trace):
                    def recording():
                        if not sent:
                            return False
                        # Same sudden group event at the start of the mocked app's recording.
                        # Local-looking, clearly external, and unidentified remain equal.
                        line = self.speak('A',900+offset) + (f", uid={uid}" if uid else '')
                        self.logcat(line)
                        return True
                    hold(sent.append, recording, lambda: sent.append('audio'), valid, trace=trace)

                self.tx.side_effect = fake_tx
                self.assertTrue(self.bridge.busy('A'))
                self.join_worker()
                self.assertEqual(sent, [200, 0])
                self.assertIn('同群收到不同按键事件', str(self.log.call_args_list))
                self.assertIn('录音预热', str(self.log.call_args_list))
                self.assertIn('未开始注入回复语音', str(self.log.call_args_list))
                if uid: self.assertNotIn(uid, str(self.log.call_args_list))
                self.assertNotIn(nonce, str(self.log.call_args_list))
                self.bridge.until = 0
                self.send(nonce)
                self.assertFalse(self.bridge.busy('A'))
                self.tx.assert_called_once()

    def test_new_verified_turn_discards_previous_prepared_transport(self):
        self.probe.side_effect = ['prior prepared reply', 'current prepared reply']
        old = self.begin(501)
        self.ack(old)
        self.send(old)
        self.join_worker()
        self.assertIsNotNone(self.bridge.ready)
        fresh = self.begin(502)
        self.ack(fresh)
        self.assertIsNone(self.bridge.ready)
        self.send(old)
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()
        self.send(fresh)
        self.join_worker()
        self.assertTrue(self.bridge.busy('A'))
        self.join_worker()
        self.tx.assert_called_once()
        self.assertEqual(self.tx.call_args.kwargs['prepared'], 'current prepared reply')

    def test_group_guard_not_substring_or_protocol_line(self):
        for name in [None, '', ' A ', 'A\nB', 'A\x1b', '不'*65]:
            self.assertIsNone(group_name(name))
        self.assertEqual(group_name('两个 组'), '两个 组')

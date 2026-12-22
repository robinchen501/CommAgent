"""Exercise the same App acknowledgment, monitor, source files and bridge as a live press.

Only synthetic local traces and fake TX; no real AI, PTT or device access.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ptt_android_live as live
import ptt_telemic as cached
from commvm.live_reply import digest, load_bridge, routes
from test_live_reply import events, native_rows, codex_ack, session_meta, C


A = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
D = 'dddddddd-dddd-dddd-dddd-dddddddddddd'


def antigravity():
    return [
        dict(type='USER_INPUT', source='USER_EXPLICIT', status='DONE', step_index=4,
             content='<USER_REQUEST>\n测试\n</USER_REQUEST>\n<ADDITIONAL_METADATA></ADDITIONAL_METADATA>'),
        dict(type='PLANNER_RESPONSE', source='MODEL', status='DONE', step_index=5, content='收到'),
    ]


class GroupReplies(unittest.TestCase):
    def setUp(self):
        def mock(*args, **kwargs):
            p = patch(*args, **kwargs)
            m = p.start()
            self.addCleanup(p.stop)
            return m

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.rt = Path(d.name).resolve()
        mock('pathlib.Path.home', return_value=self.rt)
        mock('builtins.print')
        self.tx = mock('commvm.live_reply.transmit')
        self.probe = mock('commvm.live_reply.prepare_turn', return_value='checked')
        self.render = mock('commvm.live_reply.render', return_value=b'\x10\x27'*1600)
        self.stop = threading.Event()
        self.monitor = live.GroupFollowMonitor()
        self.monitor._thread = Mock()
        self.monitor._thread.is_alive.return_value = True
        self.monitor._is_known_target = lambda x: x in ('A', 'B', 'C')
        self.c = self.rt/'.codex'/'sessions'/('rollout-test-'+C+'.jsonl')
        self.a = self.rt/'.gemini'/'antigravity'/'brain'/A/'.system_generated'/'logs'/'transcript.jsonl'
        for f in self.c, self.a:
            f.parent.mkdir(parents=True)
            f.write_text(session_meta(C) if f == self.c else 'old\n')
        with sqlite3.connect(self.rt/'.codex'/'state_5.sqlite') as db:
            db.execute('CREATE TABLE threads (id TEXT, rollout_path TEXT, archived INT)')
            db.execute('INSERT INTO threads VALUES (?,?,0)', (C, str(self.c)))
        self.plan = dict(enabled=True, live=True, persistentReplies=True, voice='Tingting',
                         limit=100, rate=180, groups=dict(codex='A', antigravity='B', other='C'),
                         clients=dict(codex=dict(enabled=True, chat=C),
                                      antigravity=dict(enabled=True, chat=A),
                                      other=dict(enabled=True, chat=C)))
        self.config = self.rt/'reply-plan.json'
        self.sid = 0
        self.load()

    def load(self):
        data = json.dumps(self.plan).encode()
        self.config.write_bytes(data)
        self.bridge = load_bridge(self.rt, self.stop, self.monitor, hashlib.sha256(data).hexdigest())
        self.addCleanup(self.bridge.close)
        self.bridge.check_sources()

    def lines(self, *lines):
        self.monitor._proc = Mock(stdout=list(lines))
        self.monitor._run()

    def start(self, group, *, prepare=True):
        self.sid += 1
        self.monitor.set_active_group(group)
        self.lines(f"onSpeakEvent :SpeakEvent{{_groupName='{group}', sid={self.sid}, _speakType=MEMBER_STARTED")
        self.monitor.pop_switch_request(group)
        self.bridge.begin(group, self.monitor.pop_same_group_press(group))
        ticket = self.bridge.pending
        self.nonce = ticket.nonce if ticket else None
        if prepare and self.nonce:
            self.prepare(C)
        self.sent_at = time.time()

    def prepare(self, chat, cached_clip=False):
        self.control('REPLY_PREPARE:'+self.nonce+':'+chat+'\nKEEP_WAITING\n', cached_clip, prepared=True)

    def append(self, path, rows, *, at=None):
        if path != self.a:
            rows = native_rows(rows, self.sent_at if at is None else at)
        with path.open('a') as f:
            for row in rows:
                f.write(json.dumps(row)+'\n')

    def control(self, text, cached_clip=False, *, prepared=False):
        read, write = os.pipe()
        with os.fdopen(read) as pipe, patch.object(sys, 'stdin', pipe):
            with os.fdopen(write, 'w') as writer:
                writer.write(text)
            # End this otherwise unchanged final-capture reader only after its
            # first parsed Prepare; no fake OK is allowed to approve a turn.
            if prepared:
                def stop_after_prepare(original):
                    def read_line(timeout):
                        message = original(timeout)
                        if message == 'KEEP_WAITING':
                            raise EOFError('pipe fixture ended')
                        return message
                    return read_line
                mod = cached if cached_clip else live
                with patch.object(mod, 'app_message', side_effect=stop_after_prepare(mod.app_message)), \
                        self.assertRaises(EOFError):
                    self.read_control(cached_clip)
            else:
                self.read_control(cached_clip)

    def read_control(self, cached_clip):
        if cached_clip:
            self.assertTrue(cached.wait_for_app(self.stop, 1, bridge=self.bridge))
        else:
            with patch.object(live, 'drain_raw_frames', return_value=[]):
                self.assertTrue(live.wait_for_app_draining(None, None, self.stop, 1,
                                                           bridge=self.bridge))

    def ack(self, client='codex', text='测试', cached_clip=False, nonce=None, at=None):
        tag = (codex_ack(nonce or self.nonce or '-', text, self.sent_at if at is None else at)
               if client == 'codex' else f'{client}:{digest(text)}')
        self.control(f'OK:{tag}\n', cached_clip)

    def join(self, worker=None):
        thread = worker or self.bridge.worker
        thread.join(3)
        self.assertFalse(thread.is_alive())

    def send(self, group):
        self.join()
        self.assertTrue(self.bridge.busy(group))
        self.join()
        self.bridge.until = 0  # Skip the real echo guard between independent turns.
        self.assertFalse(self.bridge.busy(group))

    def test_successive_turns_and_first_cached_utterance(self):
        for group in ['A', 'A', 'B', 'A']:
            self.start(group)
            if group == 'A':
                self.append(self.c, events())
                self.ack()
            else:
                self.append(self.a, antigravity())
                self.ack('antigravity', cached_clip=True)
            self.send(group)
        self.assertEqual([x.args[1] for x in self.tx.call_args_list], ['A', 'A', 'B', 'A'])
        self.assertEqual([x.args[0] for x in self.render.call_args_list], ['完成', '完成', '收到', '完成'])

    def test_different_client_or_unknown_or_disabled_group(self):
        self.start('A')
        self.append(self.c, events())
        self.ack('antigravity')
        self.assertIsNone(self.bridge.worker)
        self.plan['clients']['codex']['enabled'] = False
        self.load()
        for group in ('A', 'C', 'D', 'BA'):
            self.start(group)
            self.assertIsNone(self.bridge.pending)
        self.plan['groups']['other'] = ' b '
        self.assertFalse(routes(self.plan))
        self.tx.assert_not_called()

    def test_no_implicit_fallback_or_unverified_press(self):
        self.plan.update(chat=C, clients={})
        self.assertFalse(routes(self.plan))
        self.bridge.begin('A', ('A','0',0))
        self.bridge.begin('A', ('B','1',0))
        self.bridge.begin('A', ('A','2',0))
        self.probe.assert_not_called()
        self.tx.assert_not_called()

    def test_bad_chat_does_not_break_other_client(self):
        self.plan['clients']['codex']['chat'] = A  # Correct syntax, not a verified Codex chat.
        self.load()
        self.start('A')
        self.assertIsNone(self.bridge.pending)
        self.assertEqual(list(self.bridge.routes), ['B'])
        self.tx.assert_not_called()

    def test_wrong_chat_and_incomplete_answer(self):
        self.start('A')
        self.append(self.a, antigravity())
        self.append(self.c, events()[:3])
        self.ack()
        self.bridge.busy('B')
        self.join()
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_switch_back_while_waiting_never_replays(self):
        self.start('A')
        self.ack()
        old = self.bridge.worker
        for name in ('B', 'A'):
            self.lines("GroupHelper onGroupEvent: GroupEvent{group=Group{name='"+name+"'}, type=CURRENT")
        self.append(self.c, events())
        self.join(old)
        self.assertFalse(self.bridge.busy('A'))
        self.start('B')
        self.append(self.a, antigravity())
        self.ack('antigravity')
        self.send('B')
        self.tx.assert_called_once()
        self.assertEqual(self.tx.call_args.args[1], 'B')

    def test_quick_hop_and_replayed_sid_cannot_revive_answer(self):
        self.start('A')
        self.append(self.c, events())
        self.ack()
        self.join()
        self.lines("onSpeakEvent :SpeakEvent{_groupName='B', sid=99, _speakType=MEMBER_STARTED",
                   "onSpeakEvent :SpeakEvent{_groupName='A', sid=1, _speakType=MEMBER_STARTED")
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_switch_while_rendering_does_not_block_next_turn(self):
        entered, released = threading.Event(), threading.Event()
        self.addCleanup(released.set)

        def render(text, *_):
            if text == '旧回复':
                entered.set()
                released.wait(4)
            return b'\x10\x27'*1600

        self.render.side_effect = render
        self.start('A')
        self.append(self.c, events('旧回复'))
        self.ack()
        old = self.bridge.worker
        self.assertTrue(entered.wait(1))
        self.bridge.cancel()
        self.start('B')
        self.append(self.a, antigravity())
        self.ack('antigravity')
        self.join()
        released.set()
        self.join(old)
        self.send('B')
        self.tx.assert_called_once()
        self.assertEqual(self.tx.call_args.args[1], 'B')

    def test_coalesced_switch_cancels_prepared_answer(self):
        self.start('A')
        self.append(self.c, events())
        self.ack()
        self.join()
        self.lines("GroupHelper onMemberListEvent: MemberList>Group{name='B', member_ingroup=1",
                   "GroupHelper onMemberListEvent: MemberList>Group{name='B', member_ingroup=0")
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_antigravity_long_text_bounded_before_synthesis(self):
        self.plan['limit'] = 1000
        self.load()
        self.start('B')
        rows = antigravity()
        text = '新闻。' * 151
        rows[1]['content'] = text
        self.render.side_effect = lambda t, *_: bytes(1600) if len(t) <= 145 else self.fail()
        self.append(self.a, rows)
        self.ack('antigravity')
        self.send('B')
        self.assertEqual(''.join(c.args[0] for c in self.render.call_args_list), text)
        self.tx.assert_called_once()

    def test_antigravity_tools_only_render_terminal_text(self):
        self.plan['clients']['antigravity'] = dict(enabled=True, followActive=True)
        self.load()
        self.start('B')
        user, final = antigravity()
        call = dict(final, content='', tool_calls=[dict(name='search_web')])
        result = dict(final, type='GENERIC', step_index=6, content='private result')
        self.append(self.a, [user, call, result,
                            dict(call, step_index=7, tool_calls=[dict(name='run_command')]),
                            dict(result, status='RUNNING', step_index=8),
                            dict(final, step_index=9)])
        self.ack('antigravity')
        self.send('B')
        self.assertEqual([x.args[0] for x in self.render.call_args_list], ['收到'])

    def test_antigravity_tools_abort_on_new_request(self):
        self.start('B')
        user, final = antigravity()
        self.append(self.a, [user, dict(final, content='', tool_calls=[dict(name='search_web')]),
                             dict(user, step_index=6), dict(final, step_index=7)])
        self.ack('antigravity')
        self.join()
        self.assertFalse(self.bridge.busy('B'))
        self.render.assert_not_called()

    def test_antigravity_untrusted_or_intermediate(self):
        for change in [dict(status='PENDING'), dict(step_index=6), dict(source='USER_EXPLICIT'),
                       dict(tool_calls=[{}]), dict(phase='commentary'), dict(is_final=False),
                       dict(type='SYSTEM_MESSAGE')]:
            self.start('B')
            rows = antigravity()
            rows[1].update(change)
            self.append(self.a, rows)
            self.ack('antigravity')
            self.join()
            self.assertFalse(self.bridge.busy('B'))
        self.start('B')
        self.append(self.a, antigravity()+antigravity())
        self.ack('antigravity')
        self.join()
        self.assertFalse(self.bridge.busy('B'))
        self.tx.assert_not_called()

    def test_recheck_chat_and_config_before_tx(self):
        self.start('A')
        self.append(self.c, events())
        self.ack()
        self.join()
        self.c.write_text(session_meta(C)+'different\n')
        self.c.write_bytes(self.c.read_bytes().replace(b'"payload"', b'"changed"'))
        self.send('A')
        self.c.write_text(session_meta(C))
        self.start('A')
        self.append(self.c, events())
        self.ack()
        self.join()
        self.config.write_bytes(b'{}')
        self.send('A')
        self.tx.assert_not_called()

    def follow_active(self):
        self.plan['clients']['codex']['followActive'] = True
        # A prior UUID is retained but must never be the fallback.
        self.load()
        self.d = self.c.with_name('rollout-second-'+D+'.jsonl')
        self.d.write_text(session_meta(D))
        with sqlite3.connect(self.rt/'.codex'/'state_5.sqlite') as db:
            db.execute('INSERT INTO threads VALUES (?,?,0)', (D, str(self.d)))

    def from_chat(self, chat, text, *, cached_clip=False):
        self.start('A', prepare=False)
        self.prepare(chat, cached_clip)
        self.sent_at = time.time()
        path = self.c if chat == C else self.d
        other = self.d if chat == C else self.c
        # The same user question in two projects, with different final replies.
        self.append(other, events('另一个项目'))
        self.append(path, events(text))
        self.ack(cached_clip=cached_clip)
        self.send('A')

    def test_follow_active_without_rebinding_same_and_different_project(self):
        self.follow_active()
        for id, text in ((C, '第一条'), (C, '同聊天第二条'), (D, '另一个项目第三条'), (C, '返回第一聊天')):
            self.from_chat(id, text, cached_clip=id == D)
        self.assertEqual([x.args[0] for x in self.render.call_args_list],
                         ['第一条', '同聊天第二条', '另一个项目第三条', '返回第一聊天'])
        self.assertEqual([c.args[1] for c in self.tx.call_args_list], ['A'] * 4)

    def test_chat_changes_after_enter_never_redirect_the_ticket(self):
        self.follow_active()
        self.start('A', prepare=False)
        self.prepare(D)
        self.sent_at = time.time()
        self.ack()
        original = self.bridge.worker
        # A stale PREPARE for a new visible UI location is not accepted after
        # Enter. The original path must receive its own final answer.
        self.bridge.prepare(self.nonce + ':' + C)
        self.append(self.c, events('换项目后的回复'))
        self.append(self.d, events('已提交的原聊天'))
        self.join(original)
        self.send('A')
        self.render.assert_called_once()
        self.assertEqual(self.render.call_args.args[0], '已提交的原聊天')
        self.tx.assert_called_once()

    def test_new_unknown_or_archived_chat_cannot_fall_back(self):
        self.follow_active()
        invalid = '99999999-9999-9999-9999-999999999999'
        for bad in ('new', invalid, D+'?hostId=remote', 'https://chatgpt.com/c/'+D, ''):
            self.start('A', prepare=False)
            self.prepare(bad)
            self.assertIsNone(self.bridge.pending.source)
            self.append(self.c, events('旧绑定不能接管'))
            self.ack()
            self.assertIsNone(self.bridge.worker)
        with sqlite3.connect(self.rt/'.codex'/'state_5.sqlite') as db:
            db.execute('UPDATE threads SET archived=1 WHERE id=?', (D,))
        self.start('A', prepare=False)
        self.prepare(D)
        self.assertIsNone(self.bridge.pending.source)
        self.ack()
        self.tx.assert_not_called()

    def test_wrong_file_session_meta_rejected(self):
        self.follow_active()
        self.d.write_text(session_meta(C))
        self.start('A', prepare=False)
        self.prepare(D)
        self.assertIsNone(self.bridge.pending.source)
        self.ack()
        self.tx.assert_not_called()

    def test_explicit_legacy_binding_must_match_current_chat(self):
        self.plan['clients']['codex'].pop('followActive', None)
        self.load()
        self.start('A', prepare=False)
        self.prepare(D)
        self.assertIsNone(self.bridge.pending.source)
        self.append(self.c, events())
        self.ack()
        self.tx.assert_not_called()
        self.start('A')
        self.append(self.c, events('固定模式仍可用'))
        self.ack()
        self.send('A')
        self.tx.assert_called_once()
        self.assertEqual(self.render.call_args.args[0], '固定模式仍可用')

    def test_codex_ack_without_current_prompt_challenge_ignored(self):
        self.follow_active()
        self.start('A', prepare=False)
        self.prepare(D)
        self.sent_at = time.time()
        self.append(self.d, events())
        self.control('OK:codex:'+digest('测试')+'\n')
        self.assertIsNone(self.bridge.worker)
        self.start('A', prepare=False)
        self.prepare(D)
        self.sent_at = time.time()
        self.append(self.d, events())
        self.ack(nonce='f'*32)
        self.assertIsNone(self.bridge.worker)
        self.tx.assert_not_called()

    def test_rate_limit_unfinished_or_other_trigger_is_silent(self):
        self.follow_active()
        quota = dict(type='event_msg', payload=dict(type='error', codex_error_info='usage_limit'))
        tests = (events()[:2]+[quota]+events()[2:], events()[:3]+[quota], events()[:2]+[
            dict(type='event_msg', payload=dict(type='turn_aborted'))], events()[:3]+[events()[-1]])
        for rows in tests:
            self.start('A', prepare=False)
            self.prepare(D)
            self.sent_at = time.time()
            self.append(self.d, rows)
            self.ack()
            self.join()
            self.assertFalse(self.bridge.busy('A'))
        for trigger in ('automation', 'subagent', 'interrupt'):
            self.start('A', prepare=False)
            self.prepare(D)
            self.sent_at = time.time()
            rows = list(native_rows(events(), self.sent_at))
            rows[0]['payload']['turn_attribution']['turn_trigger'] = trigger
            with self.d.open('a') as f:
                for row in rows: f.write(json.dumps(row)+'\n')
            self.ack()
            self.join()
            self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_no_start_before_deadline_is_silent(self):
        from commvm import live_reply
        self.follow_active()
        self.start('A', prepare=False)
        self.prepare(D)
        self.sent_at = time.time()
        with patch.object(live_reply, 'CONFIRM_WINDOW', .05):
            self.ack()
            self.join()
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_pre_enter_log_same_digest_does_not_match(self):
        self.follow_active()
        self.start('A', prepare=False)
        self.prepare(D)
        self.sent_at = time.time()
        self.append(self.d, events('早于回车的相同正文'), at=self.sent_at - 1.0)
        self.ack()
        self.join()
        self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

    def test_switch_after_prepare_before_enter_or_reply_cancels(self):
        self.follow_active()
        for before_enter in (True, False):
            self.start('A', prepare=False)
            self.prepare(D)
            self.sent_at = time.time()
            if not before_enter:
                self.ack()
                old = self.bridge.worker
            self.lines("GroupHelper onGroupEvent: GroupEvent{group=Group{name='B'}, type=CURRENT",
                       "GroupHelper onGroupEvent: GroupEvent{group=Group{name='A'}, type=CURRENT")
            self.append(self.d, events())
            if before_enter:
                self.ack()
            else:
                self.join(old)
            self.assertFalse(self.bridge.busy('A'))
        self.tx.assert_not_called()

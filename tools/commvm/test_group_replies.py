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
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ptt_android_live as live
import ptt_telemic as cached
from commvm.live_reply import digest, load_bridge, routes
from test_live_reply import events


C = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
A = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'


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
            f.write_bytes(b'old\n')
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

    def start(self, group):
        self.sid += 1
        self.monitor.set_active_group(group)
        self.lines(f"onSpeakEvent :SpeakEvent{{_groupName='{group}', sid={self.sid}, _speakType=MEMBER_STARTED")
        self.monitor.pop_switch_request(group)
        self.bridge.begin(group, self.monitor.pop_same_group_press(group))

    def append(self, path, rows):
        with path.open('a') as f:
            for row in rows:
                f.write(json.dumps(row)+'\n')

    def ack(self, client='codex', text='测试', cached_clip=False):
        read, write = os.pipe()
        with os.fdopen(read) as pipe, patch.object(sys, 'stdin', pipe):
            with os.fdopen(write, 'w') as writer:
                writer.write(f'OK:{client}:{digest(text)}\n')
            if cached_clip:
                self.assertTrue(cached.wait_for_app(self.stop, 1, bridge=self.bridge))
            else:
                with patch.object(live, 'drain_raw_frames', return_value=[]):
                    self.assertTrue(live.wait_for_app_draining(None, None, self.stop, 1,
                                                               bridge=self.bridge))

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
        self.c.write_bytes(b'different\n')
        self.send('A')
        self.start('A')
        self.append(self.c, events())
        self.ack()
        self.join()
        self.config.write_bytes(b'{}')
        self.send('A')
        self.tx.assert_not_called()

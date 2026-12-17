"""Synthetic SDK rows and fake key/PCM sinks, never an Android process."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from commvm.own_floor import ExactFloor, Member, Scope, frame, member, scope_and_clock
from commvm import radio_tx
import ptt_android_live as live


OWNER = Scope(uid=10222, pid=313)
EPOCH = 1_900_123_456_000
GID = '71'
GROUP = 'test-group'
OLD = '143'
SID = '310'
UID = '333'


def row(tag, text, offset, actor=OWNER):
    tick = EPOCH + offset
    return f'{tick//1000}.{tick%1000:03} {actor.uid} {actor.pid} 12 D {tag:<18}: {text}'


def process_read(actor=OWNER, version=b'2.24.20', build=b'550'):
    return (f'proc {actor.uid} {actor.pid}\n'.encode() + b'versionCode=' + build
            + b'\nversionName=' + version + f'\nclock {EPOCH//1000}.000000000\n'.encode())


def request(offset=15, actor=OWNER, gid=GID, group=GROUP):
    return row('PocSpeakManager',
               f"requestMic: Group{{locking=0, creator_type=0, gid={gid}, type=1, name='{group}', "
               "member_count=2, session=GroupSession{speaking=false}}", offset, actor)


def grant(offset=50, actor=OWNER, sid=SID, gid=GID, result=0, self_gid=GID, uid=UID):
    return row('session', f'session_on_msg_requestmic result:{result} sid:{sid} gid:{gid} '
               f'self->uid:{uid} self->gid:{self_gid} self->status=1', offset, actor)


def speak(sid=SID, offset=51, actor=OWNER, gid=GID, group=GROUP, uid=UID, kind='MEMBER_STARTED'):
    return row('LogUtils-A', f"MediaHelper onSpeakEvent :SpeakEvent{{_uid={uid}, _userName='', "
               f"_gid={gid}, _groupName='{group}', duration=0, size=0, sid={sid}, reason=0, "
               f"_speakType={kind}}}", offset, actor)


class FloorProofTests(unittest.TestCase):
    def setUp(self):
        self.origin = Member(GROUP,GID,OLD,'151')

    def sequence(self):
        exact = ExactFloor(OWNER)
        lease = exact.begin(object(),self.origin,EPOCH,OWNER)
        self.assertIsNotNone(lease)
        return exact, lease

    def accept_member(self, exact, line, group=GROUP, sid=SID):
        header = frame(line)
        return exact.exact_echo(header,member(header,group,sid))

    def test_real_schema_order_grants_one_stream_and_one_echo_only(self):
        exact, lease = self.sequence()
        # Observed order is requestMic, native requestmic result=0, then Java MEMBER_STARTED.
        self.assertFalse(exact.native(frame(request())))
        self.assertFalse(exact.ready(lease))
        self.assertFalse(exact.native(frame(grant())))
        self.assertFalse(exact.ready(lease))  # A local result without the actual echo cannot send.
        self.assertTrue(self.accept_member(exact,speak(offset=50)))  # log ms can be equal
        self.assertTrue(exact.ready(lease))
        self.assertFalse(self.accept_member(exact,speak(offset=52)))  # duplicate echo never re-arms
        self.assertFalse(exact.ready(lease))
        exact.close(lease)
        repeat = exact.begin(object(),self.origin,EPOCH,OWNER)
        self.assertIsNotNone(repeat)
        self.assertFalse(exact.native(frame(request())))
        self.assertTrue(exact.native(frame(grant())))  # retired SID
        self.assertFalse(exact.ready(repeat))

    def test_exact_same_uid_without_exact_stream_or_process_never_passes(self):
        for other in (
            speak(sid='399'),                           # another device on the same account
            speak(actor=Scope(OWNER.uid,OWNER.pid+1)),   # process changed; even matching ids fail
            speak(actor=Scope(OWNER.uid+1,OWNER.pid)),   # untrusted UID
            speak(gid='82'),                            # same visible name, different GID
            speak(group='other-group'),                 # different selected group
            speak(uid='444'),                           # unrelated speaker
            speak(offset=1601),                         # late exact echo
        ):
            with self.subTest(case=other[:28]):
                exact, lease = self.sequence()
                exact.native(frame(request()))
                exact.native(frame(grant()))
                self.assertFalse(self.accept_member(exact,other))
                self.assertFalse(exact.ready(lease))

    def test_missing_out_of_order_untrusted_stale_conflicting_or_denied_record_abort(self):
        episodes = (
            [grant()],                              # grant is not a new local request
            [request(0),grant()],                   # buffered request on start watermark
            [request(-1),grant()],                  # buffered request before watermark
            [request(),grant(offset=14)],           # reversed ordering
            [request(),grant(offset=1601)],         # stale authorization
            [request(),grant(self_gid='84')],       # claimed local group mismatch
            [request(),grant(sid='0')],             # no real stream ID
            [request(),grant(result=7)],            # sender not granted floor
            [request(),grant(actor=Scope(OWNER.uid,OWNER.pid+1))],
            [request(group='elsewhere'),grant()],
            [request(),request(offset=16),grant()],
            [request(),grant(),grant(offset=53)],
        )
        for lines in episodes:
            with self.subTest(case=len(lines)):
                exact, lease = self.sequence()
                self.assertTrue(any(exact.native(frame(l)) for l in lines))
                self.assertFalse(self.accept_member(exact,speak()))
                self.assertFalse(exact.ready(lease))

    def test_unknown_or_interleaved_early_member_is_not_paused_waiting_for_a_grant(self):
        exact, lease = self.sequence()
        self.assertFalse(exact.native(frame(request())))
        self.assertFalse(self.accept_member(exact,speak(offset=49)))
        self.assertFalse(exact.ready(lease))
        self.assertTrue(exact.native(frame(grant())))
        self.assertFalse(self.accept_member(exact,speak()))
        exact.close(lease)
        self.assertIsNone(exact.begin(object(),self.origin,EPOCH,OWNER))  # unfinished request fenced

    def test_sdk_version_process_restart_unresolved_and_unlogged_rows(self):
        self.assertIsNone(scope_and_clock(lambda *a:process_read(version=b'2.24.21')))
        self.assertIsNone(scope_and_clock(lambda *a:process_read(build=b'551')))
        self.assertIsNone(scope_and_clock(lambda *a:process_read()+b'proc 10222 415\n'))
        self.assertEqual(scope_and_clock(lambda *a:process_read()),(OWNER,EPOCH))
        exact, lease = self.sequence()
        self.assertFalse(exact.native(frame(request())))
        self.assertFalse(exact.native(frame(grant())))
        self.assertTrue(self.accept_member(exact,speak()))
        died = row('am_proc_died',f'[0,{OWNER.pid},com.ifengyu.intercom,0,2]',75,Scope(1000,41))
        self.assertTrue(exact.process_event(frame(died)))
        self.assertFalse(exact.ready(lease))
        exact.close(lease)
        self.assertIsNone(exact.begin(object(),self.origin,EPOCH,OWNER))
        self.assertIsNone(frame("PocSpeakManager: requestMic: Group{gid=71}"))


class LocalFloorPermitIntegration(unittest.TestCase):
    def mock_monitor(self):
        monitor = live.GroupFollowMonitor(strict_manual=True)
        monitor._own_floor = ExactFloor(OWNER)
        monitor._thread = Mock(is_alive=Mock(return_value=True))
        monitor.set_active_group(GROUP)
        monitor._is_known_target = lambda name: name == GROUP
        self.logs(monitor,speak(sid=OLD,uid='151',offset=-100))
        monitor.pop_switch_request(GROUP)
        monitor.reply_muted = GROUP
        token = monitor.reply_current(GROUP,OLD)
        self.assertIsNotNone(token)
        return monitor, token

    def logs(self, monitor, *lines):
        monitor._proc = Mock(stdout=lines)
        monitor._run()

    def test_owned_echo_retires_no_original_press_and_releases_once(self):
        monitor, token = self.mock_monitor()
        permit = monitor.tx_floor(token,GROUP)
        edges = []
        def touch(pressure):
            edges.append(pressure)
            if pressure == 200:
                self.logs(monitor,request(),grant(),speak())
        with patch.object(radio_tx,'CAPTURE_WARMUP',0):
            try:
                radio_tx.hold(touch,lambda: bool(edges),lambda:edges.append('own pcm'),
                              lambda:monitor.reply_current(GROUP,OLD) is token,
                              arm_floor=lambda:permit.arm(lambda *a:process_read()),
                              verify_floor=lambda:permit.ready(lambda *a:process_read()))
            finally:
                permit.close()
        self.assertEqual(edges,[200,'own pcm',0])
        self.assertIs(monitor.reply_current(GROUP,OLD),token)
        # A later duplicate no longer has an active lease and invalidates the source.
        self.logs(monitor,speak(offset=200))
        self.assertIsNone(monitor.reply_current(GROUP,OLD))

    def test_not_ready_process_changed_second_talker_and_missing_proof_never_inject(self):
        for native, check_actor in (
            ([request()],OWNER),
            ([request(),grant(),speak()], Scope(OWNER.uid,OWNER.pid+1)),
            ([request(),grant(),speak(),speak(sid='399',offset=70)],OWNER),
            ([request(),speak(offset=45),grant()],OWNER),
        ):
            with self.subTest(case=len(native)):
                monitor, token = self.mock_monitor()
                permit = monitor.tx_floor(token,GROUP)
                edges = []
                def touch(pressure):
                    edges.append(pressure)
                    if pressure == 200: self.logs(monitor,*native)
                with patch.object(radio_tx,'CAPTURE_WARMUP',0), self.assertRaises(RuntimeError):
                    try:
                        radio_tx.hold(touch,lambda:bool(edges),self.fail,
                                      lambda:monitor.reply_current(GROUP,OLD) is token,
                                      arm_floor=lambda:permit.arm(lambda *a:process_read()),
                                      verify_floor=lambda:permit.ready(lambda *a:process_read(check_actor)))
                    finally:
                        permit.close()
                self.assertEqual(edges,[200,0])

    def test_unverified_version_does_not_even_press(self):
        monitor, token = self.mock_monitor()
        permit = monitor.tx_floor(token,GROUP)
        edges = []
        with self.assertRaisesRegex(RuntimeError,'local floor unavailable'):
            radio_tx.hold(edges.append,lambda:False,self.fail,lambda:True,
                          arm_floor=lambda:permit.arm(lambda *a:process_read(build=b'549')),
                          verify_floor=self.fail)
        self.assertEqual(edges,[])

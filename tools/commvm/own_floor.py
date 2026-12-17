"""Fail-closed, manual-only attribution of the measured Xiaomi client floor grant.

This parses control metadata, never chat, tokens, nicknames, or audio. Local recorder
start, an account match, and proximity in time are not grants.
"""
from dataclasses import dataclass
import re
from subprocess import SubprocessError

# Verified emitted schema. Unknown versions/processes cannot arm this adapter.
_SDK = (b'2.24.20', b'550')
_SCOPE_CMD = (
    "ps -A -o UID,PID,NAME | awk '$3==\"com.ifengyu.intercom\" {print \"proc\", $1, $2}'; "
    "dumpsys package com.ifengyu.intercom | awk '/^[[:space:]]*version(Code|Name)=/ {print $1}'; "
    "date '+clock %s.%N'"
)
_FRESH_MS = 1600
_MAX_SEEN_GRANTS = 256
_NUM = r'[1-9][0-9]{0,19}'
_HEADER = re.compile(r'^\s*(\d{10})\.(\d{3,9})\s+(\d{1,10})\s+(\d{1,10})\s+\d{1,10}\s+[A-Z]\s+([^:]+):\s*(.*)$')
_ACK = re.compile(rf'^session_on_msg_requestmic\s+result:0\s+sid:({_NUM})\s+gid:({_NUM})\s+'
                  rf'self->uid:({_NUM})\s+self->gid:({_NUM})(?:\s|$)')
_REQUEST = 'requestMic: Group{'
_CALLBACK = 'session_on_msg_requestmic '


@dataclass(frozen=True)
class Scope:
    uid: int
    pid: int


def scope_and_clock(adb):
    """Read live process metadata and the Android clock using the isolated ADB."""
    try:
        data = adb('shell', _SCOPE_CMD)
        if not isinstance(data, bytes):
            return None
        rows = data.splitlines()
    except (OSError, RuntimeError, ValueError, SubprocessError):
        return None
    if sorted(r for r in rows if r.startswith((b'versionName=', b'versionCode='))) != [
        b'versionCode=' + _SDK[1], b'versionName=' + _SDK[0]
    ]:
        return None
    owners = [re.fullmatch(rb'proc ([1-9]\d{0,9}) ([1-9]\d{0,9})', r) for r in rows if r.startswith(b'proc ')]
    clocks = [re.fullmatch(rb'clock (\d{10})\.(\d{3,9})', r) for r in rows if r.startswith(b'clock ')]
    if len(owners) != 1 or owners[0] is None or len(clocks) != 1 or clocks[0] is None:
        return None
    return (Scope(int(owners[0][1]), int(owners[0][2])),
            int(clocks[0][1])*1000 + int(clocks[0][2][:3]))


@dataclass(frozen=True)
class Row:
    clock: int
    actor: Scope
    tag: str
    body: str


def frame(line):
    match = _HEADER.fullmatch(line.rstrip('\r\n'))
    if not match:
        return None
    sec, frac, uid, pid, tag, body = match.groups()
    return Row(int(sec)*1000 + int(frac[:3]), Scope(int(uid), int(pid)), tag.strip(), body)


def number(body, key):
    hits = re.findall(rf"(?:^|[{{, ]){key}=({_NUM})(?=[, }}]|$)", body)
    return hits[0] if len(hits) == 1 else None


@dataclass(frozen=True)
class Member:
    group: str
    gid: str
    sid: str
    uid: str


def member(row, group, sid):
    if not row or row.tag != 'LogUtils-A':
        return None
    gid, uid = number(row.body, '_gid'), number(row.body, '_uid')
    groups = re.findall(r"(?:^|[ ,{])_groupName='([^'\r\n]+)'(?=[, }]|$)", row.body)
    if (not gid or not uid or not re.fullmatch(_NUM, sid)
            or number(row.body, 'sid') != sid or groups != [group]):
        return None
    return Member(group, gid, sid, uid)


@dataclass
class Lease:
    original_press: object
    target: Member
    watermark: int
    request: int = 0
    grant: int = 0
    own_sid: str = ''
    own_uid: str = ''
    echoed: bool = False
    failed: bool = False


class ExactFloor:
    """Access only on the monitor's lock. Positive proof is one-use per press."""
    def __init__(self, scope):
        self.scope = scope
        self.lease = None
        self.unresolved = False
        self.seen_grants = set()

    def begin(self, token, target, watermark, scope):
        if (self.unresolved or self.lease is not None or target is None or self.scope != scope
                or len(self.seen_grants) >= _MAX_SEEN_GRANTS):
            return None
        self.lease = Lease(token, target, watermark)
        return self.lease

    def fail(self):
        if self.lease is not None:
            self.lease.failed = True

    def ready(self, lease):
        return self.lease is lease and lease is not None and lease.echoed and not lease.failed

    def close(self, lease):
        if self.lease is lease and lease is not None:
            if lease.request and not lease.echoed:
                self.unresolved = True
            self.lease = None

    def _in_attempt(self, row):
        p = self.lease
        return (p is not None and not p.failed and row.actor == self.scope
                and p.watermark < row.clock <= p.watermark + _FRESH_MS)

    def process_event(self, row):
        """Android ActivityManager events from system UID only."""
        if not row or row.actor.uid != 1000 or row.tag not in ('am_proc_start', 'am_proc_died'):
            return False
        parts = row.body.strip('[]').split(',')
        if row.tag == 'am_proc_died':
            obsolete = (len(parts) >= 3 and parts[1].strip() == str(self.scope.pid)
                        and parts[2].strip() == 'com.ifengyu.intercom')
        else:
            obsolete = (len(parts) >= 4 and parts[3].strip() == 'com.ifengyu.intercom'
                        and (parts[1].strip() != str(self.scope.pid) or parts[2].strip() != str(self.scope.uid)))
        if not obsolete:
            return False
        self.unresolved = True
        self.fail()
        return True

    def native(self, row):
        """Return True only for a control conflict that invalidates a live press."""
        if not row:
            return False
        request = row.tag == 'PocSpeakManager' and row.body.startswith('requestMic:')
        callback = row.tag == 'session' and row.body.startswith(_CALLBACK)
        if not request and not callback:
            return False
        ack = _ACK.match(row.body) if callback else None
        p = self.lease
        if p is None:
            if row.actor == self.scope:
                # Never reuse a prior locally granted stream. A request outside our
                # lease cannot be attributed or cleaned up by our state machine.
                if request:
                    self.unresolved = True
                elif ack and len(self.seen_grants) < _MAX_SEEN_GRANTS:
                    self.seen_grants.add((ack[2], ack[1]))
            return False
        if not self._in_attempt(row):
            self.fail()
            return True
        if request:
            if p.request or not row.body.startswith(_REQUEST):
                self.fail()
                return True
            prefix = row.body.partition(', session=')[0]
            names = re.findall(r"(?:^|[ ,{])name='([^'\r\n]+)'(?=[, }]|$)", prefix)
            if names != [p.target.group] or number(prefix, 'gid') != p.target.gid:
                self.fail()
                return True
            p.request = row.clock
        else:
            if (not ack or not p.request or p.grant or row.clock < p.request
                    or ack[2] != p.target.gid or ack[4] != ack[2]
                    or ack[1] == p.target.sid or (ack[2], ack[1]) in self.seen_grants
                    or len(self.seen_grants) >= _MAX_SEEN_GRANTS):
                self.fail()
                return True
            p.own_sid, p.own_uid, p.grant = ack[1], ack[3], row.clock
            self.seen_grants.add((ack[2], ack[1]))
        return False

    def exact_echo(self, row, event):
        p = self.lease
        if (row and event and self._in_attempt(row) and p.grant and not p.echoed and row.clock >= p.grant
                and event == Member(p.target.group, p.target.gid, p.own_sid, p.own_uid)):
            p.echoed = True
            return True
        self.fail()
        return False

class FloorPermit:
    def __init__(self, monitor, token, group):
        self._monitor = monitor
        self._token = token
        self._group = group
        self._lease = None

    def arm(self, adb):
        source = scope_and_clock(adb)
        if source is None:
            return False
        self._lease = self._monitor.arm_own_floor(self._token, self._group, *source)
        return self._lease is not None

    def ready(self, adb):
        if not self._monitor.own_floor_ready(self._lease):
            return False
        # Revalidate the actual package process immediately before the first PCM.
        # A restart cannot reuse the earlier process/clock proof.
        current = scope_and_clock(adb)
        return current is not None and self._monitor.own_floor_ready(self._lease, current[0])

    def close(self):
        lease, self._lease = self._lease, None
        if lease is not None:
            self._monitor.close_own_floor(lease)

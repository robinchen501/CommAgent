"""Single-shot CommVM transport. No retries, no host audio output."""
import re
import subprocess
import sys
import time
import threading
import xml.etree.ElementTree as ET


def button(xml, group):
    root = ET.fromstring(xml.split(b'</hierarchy>')[0]+b'</hierarchy>')
    def field(key):
        node, = [n for n in root.iter('node') if n.get('resource-id') ==
                 'com.ifengyu.intercom:id/'+key]
        return node
    if field('title').get('text') != group:
        raise ValueError('unexpected channel')
    b = field('ll_hold_on_to_speak')
    if b.get('enabled') != 'true':
        raise ValueError('PTT disabled')
    left, top, right, bottom = map(int, re.findall(r'-?\d+', b.get('bounds', '')))
    if not (0 <= left < right <= 540 and 0 <= top < bottom <= 960):
        raise ValueError('unexpected viewport')
    return (left+right)//2, (top+bottom)//2


def hold(touch, recording, inject, valid, timeout=2):
    if not valid() or recording() or not valid():
        raise RuntimeError('busy or cancelled')
    try:
        touch(200)
        end = time.monotonic()+timeout
        while valid() and time.monotonic() < end:
            if recording():
                if valid() and time.monotonic() < end:
                    inject()
                    return
                break
            time.sleep(.06)
        raise RuntimeError('recording not confirmed')
    finally:
        touch(0)


def isolated_music(dump):
    # In single-AVD mode scrcpy is the active sink. Muting the entire
    # stream here would silence incoming speech. Require speaker index zero.
    music = dump.split(b'- STREAM_MUSIC:', 1)
    if len(music) != 2:
        return False
    block = music[1].split(b'\n- STREAM_', 1)[0]
    if re.search(rb'(?m)^\s*Muted: true\s*$', block):
        return True
    return bool(re.search(rb'(?m)^\s*Devices: remote_submix\(8000\)\s*$', block)
                and re.search(rb'(?m)^\s*Current:.*?\b2 \(speaker\): 0(?:,|$)', block))


def transmit(rt, group, pcm, valid):
    import grpc
    sys.path.insert(0, str(rt/'grpc_gen'))
    try:
        import emulator_controller_pb2 as pb
        import emulator_controller_pb2_grpc as rpc
    finally:
        sys.path.pop(0)
    lab = rt/'voice-lab'
    # Bind the exact isolated instance, never auto-pick the first connected device.
    profile = lab/'tx-profile'
    def adb(*args):
        return subprocess.check_output([str(lab/'api35/sdk/platform-tools/adb'),
            '-P','5059','-s','emulator-5588',*args], timeout=4, stderr=subprocess.DEVNULL)
    if adb('emu','avd','name').splitlines()[0] != b'CommVM':
        raise ValueError('wrong AVD')
    if not isolated_music(adb('shell','dumpsys audio')):
        raise ValueError('media not muted')
    if not 1600 <= len(pcm) <= 55*16000 or len(pcm)%2:
        raise ValueError('invalid PCM')
    cert = (profile/'cert').read_bytes()
    creds = grpc.ssl_channel_credentials(cert, (profile/'key').read_bytes(), cert)
    with grpc.secure_channel('127.0.0.1:8568', creds, options=[('grpc.enable_retries',0)]) as ch:
        grpc.channel_ready_future(ch).result(timeout=3)
        stub = rpc.EmulatorControllerStub(ch)
        x,y = button(adb('exec-out','uiautomator','dump','/dev/tty'), group)
        if b'com.ifengyu.intercom.ui.talk.TalkActivity' not in adb('shell','dumpsys window | grep mCurrentFocus'):
            raise ValueError('wrong activity')
        def touch(pressure):
            stub.sendTouch(pb.TouchEvent(touches=[pb.Touch(x=x,y=y,identifier=0,
                           pressure=pressure)]),timeout=2)
        def recording():
            state = adb('shell','cmd appops get com.ifengyu.intercom RECORD_AUDIO')
            return any(b'RECORD_AUDIO: allow' in line and b'running' in line
                       for line in state.splitlines())
        def inject():
            data = bytes(11200)+pcm+bytes(4800)
            data += bytes(-len(data)%320)
            fmt = pb.AudioFormat(samplingRate=8000,channels=0,format=1)
            stream_packets(stub.injectAudio, data,
                           lambda chunk: pb.AudioPacket(format=fmt,audio=chunk), valid)
        if not isolated_music(adb('shell','dumpsys audio')):
            raise ValueError('audio route changed')
        hold(touch, recording, inject, valid)

def stream_packets(inject, data, make_packet, valid):
    """Only the caller polls validity. gRPC iterates packets on a separate thread."""
    cancelled = threading.Event()

    def packets():
        start = time.monotonic()
        for i in range(0,len(data),320):
            if cancelled.is_set():
                return
            yield make_packet(data[i:i+320])
        cancelled.wait(max(0, start + len(data)/16000 + .18 - time.monotonic()))

    call = inject.future(packets(),timeout=len(data)/16000+2)
    try:
        while not call.done():
            if not valid():
                raise RuntimeError('stopped')
            time.sleep(.03)
        call.result()
    finally:
        cancelled.set()
        if not call.done():
            call.cancel()

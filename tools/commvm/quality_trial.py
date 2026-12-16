"""Run only against the disposable, isolated CommVM. No production devices."""
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import time
import numpy as np
from audit import metrics

lab = Path(os.environ['LAB']).resolve()
sys.path.insert(0, str(Path.cwd()/'tools/voice_lab'))
import check
check.RT, check.LAB = lab.parent, lab
from clip_check import read_clip, periodic_noise, validate


def adb(*args):
    return ['%s/api35/sdk/platform-tools/adb' % lab, '-P','5059','-s','emulator-5588',*args]


def run(silent):
    with subprocess.Popen(adb('shell','-T','/data/local/tmp/live-codec'), stdout=subprocess.PIPE) as proc:
        try:
            time.sleep(.30)
            check.inject(bytes(11200)+(bytes(x.nbytes) if silent else x.tobytes())+bytes(4800))
            pair = proc.communicate(timeout=9)[0]
        finally:
            if proc.poll() is None:
                proc.kill()
    if proc.returncode or len(pair)!=104100 or set(pair[:8100:27])!={0x34}:
        raise RuntimeError('bad recording length or AMR framing: %d' % len(pair))
    with tempfile.TemporaryDirectory() as tmp:
        clip = Path(tmp)/'capture.amr'
        clip.write_bytes(pair[:8100])
        decoded = read_clip(clip)
    raw = np.frombuffer(pair[8100:],'<i2')
    ok = True
    for name, audio in [('mic', raw), ('amr', decoded)]:
        m = metrics(audio)
        print(name, 'rms=%.7f alternating=%.7f' % (m['rms'], m['alternating_rms']))
        ok &= (m['rms'] < .002 and not periodic_noise(audio)) if silent else validate(x, audio)
    return bool(ok)


if __name__ == '__main__':
    if subprocess.check_output(adb('emu','avd','name')).splitlines()[0] != b'CommVM':
        raise SystemExit('unexpected AVD')
    subprocess.run(adb('shell','cmd connectivity airplane-mode enable'),check=True)
    for _ in range(12):
        time.sleep(1)
        if b'Active default network: none' in subprocess.check_output(adb('shell','dumpsys connectivity')):
            break
    else:
        raise SystemExit('network active')
    subprocess.run(adb('push', str(lab/'live-codec'), '/data/local/tmp/live-codec'),check=True)
    subprocess.run(adb('shell','chmod 700 /data/local/tmp/live-codec'),check=True)
    x = np.fromfile(lab/'test.pcm','<i2')
    if len(x) != 36080:
        raise SystemExit('unexpected fixture')
    results = [run(i == 0) for i in range(4)]
    print('silent + speech x3',results)
    sys.exit(not all(results))

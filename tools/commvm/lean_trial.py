"""A/B/A trial on the same blank API 35 CommVM. Preserve package overrides."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
import time

from resource_probe import monitor

PACKAGES = (
    'com.google.android.googlequicksearchbox',
    'com.google.android.apps.messaging',
    'com.google.android.apps.wellbeing',
    'com.google.android.as',
    'com.google.android.apps.safetyhub',
)

EXTENDED_PACKAGES = PACKAGES + (
    'com.google.android.as.oss',
    'com.google.android.settings.intelligence',
    'com.android.chrome',
    'com.google.android.marvin.talkback',
    'com.android.printspooler',
    'com.google.android.apps.wallpaper',
    'com.android.traceur',
    'com.google.android.healthconnect.controller',
    'com.google.android.partnersetup',
    'com.google.android.cellbroadcastreceiver',
)


def blank(shell):
    packages = set(shell('pm list packages').splitlines())
    if ('package:android' not in packages or 'package:com.ifengyu.intercom' in packages
            or shell('getprop ro.kernel.qemu') != '1'
            or shell('getprop ro.build.version.sdk') != '35'):
        raise RuntimeError('requires blank API 35 emulator')
    return packages


def state(shell, package):
    dump = shell('dumpsys package ' + package)
    match = re.search(r'(?m)^\s*User 0: .*?\benabled=(\d+)\b', dump)
    if not match:
        raise ValueError('cannot determine package state: ' + package)
    return int(match[1])


@contextmanager
def lean(shell, check, *, packages=PACKAGES):
    check()
    available = blank(shell)
    original = {p: state(shell, p) for p in packages if 'package:'+p in available}
    changed = {}
    try:
        for package, previous in original.items():
            if previous not in (0, 1):
                continue
            check()
            changed[package] = previous
            shell('pm disable-user --user 0 ' + package)
            if state(shell, package) != 3:
                raise RuntimeError('disable failed: ' + package)
        if not changed:
            raise RuntimeError('no eligible packages')
        yield len(changed)
    finally:
        failed = []
        for package, previous in reversed(list(changed.items())):
            check()
            action = 'default-state' if previous == 0 else 'enable'
            try:
                shell('pm ' + action + ' --user 0 ' + package)
                if state(shell, package) != previous:
                    failed.append(package)
            except (ValueError, subprocess.SubprocessError):
                failed.append(package)
        if failed:
            raise RuntimeError('restore failed: ' + ', '.join(failed))


def run(adb, pid, images, samples, *, packages=PACKAGES):
    cmd = [str(adb), '-P', '5059', '-s', 'emulator-5588']

    def read(args):
        return subprocess.check_output(args, stdin=subprocess.DEVNULL,
                                       timeout=10, text=True).strip()

    def shell(command):
        return read(cmd + ['shell', command])

    def check():
        if pid < 1 or images.resolve().name != 'isolated-sdk':
            raise ValueError('expected disposable SDK')
        opened = set(read(['lsof', '-nP', '-p', str(pid), '-Fn']).splitlines())
        if not all('n'+str(images.resolve()/name) in opened for name in ('vendor.img','system.img')):
            raise RuntimeError('unexpected disks')
        if read(cmd+['emu', 'avd', 'name']).splitlines()[0] != 'CommVM':
            raise RuntimeError('unexpected AVD')
        if shell('cat /proc/sys/kernel/random/boot_id') != boot:
            raise RuntimeError('device changed')

    def measure(label):
        check()
        print(label, flush=True)
        for i in range(2):
            print(shell('grep -E "^(MemAvailable|SwapFree|SwapTotal):" /proc/meminfo; '
                        'grep -E "^pswp(in|out) " /proc/vmstat'))
            if not i:
                monitor(samples, pid)
        check()

    boot = shell('cat /proc/sys/kernel/random/boot_id')
    if not re.fullmatch('[a-f0-9-]{36}', boot):
        raise RuntimeError('missing boot identity')
    check()
    blank(shell)
    measure('baseline')
    with lean(shell, check, packages=packages) as count:
        time.sleep(12)
        measure('lean packages=' + str(count))
    time.sleep(12)
    measure('restored overrides')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('adb', type=Path)
    parser.add_argument('pid', type=int)
    parser.add_argument('images', type=Path)
    parser.add_argument('--samples', type=int, default=41, choices=range(21, 122))
    parser.add_argument('--profile', choices=('standard', 'extended'), default='standard')
    args = parser.parse_args()
    pkgs = EXTENDED_PACKAGES if args.profile == 'extended' else PACKAGES
    run(args.adb, args.pid, args.images, args.samples, packages=pkgs)

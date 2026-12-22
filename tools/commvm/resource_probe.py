"""Read one ARM64 emulator process without ADB, recording no command arguments."""
import argparse
import math
import statistics
import subprocess
import time


def sample(rows, expected=None):
    matches = [line.split(None, 3) for line in rows.splitlines()
               if line.rstrip().endswith(('/qemu-system-aarch64', '/qemu-system-aarch64-headless'))]
    if len(matches) != 1:
        raise ValueError('expected one ARM64 emulator')
    pid, rss, cpu, _ = matches[0]
    if expected is not None and int(pid) != expected:
        raise ValueError('emulator PID changed')
    return int(pid), int(rss)/1024, float(cpu)


def summarize(values):
    return (statistics.median(values), sorted(values)[math.ceil(.95*len(values))-1],
            max(values), values[-1]-values[0])


def monitor(count, pid):
    start = time.monotonic()
    memory, load = [], []
    for i in range(count):
        time.sleep(max(0, start+i-time.monotonic()))
        rows = subprocess.check_output(['ps', '-axo', 'pid,rss,%cpu,comm'], text=True)
        pid, rss, cpu = sample(rows, pid)
        memory.append(rss)
        load.append(cpu)
    print(f'pid={pid} samples={count} elapsed_s={time.monotonic()-start:.2f}')
    for label, values in [('rss_MiB', memory), ('cpu_pct', load)]:
        print(label, 'median=%.2f p95=%.2f max=%.2f delta=%.2f' % summarize(values))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--pid', type=int)
    p.add_argument('--samples', type=int, default=61)
    args = p.parse_args()
    if not 2 <= args.samples <= 86401:
        p.error('expected 2 to 86401 samples')
    monitor(args.samples, args.pid)

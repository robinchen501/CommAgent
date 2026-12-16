"""Measure actual pipe arrivals. No audio devices, network or saved recordings."""
import argparse
import resource
import subprocess
import threading
import time


def run(binary, seconds):
    data = bytes(range(251)) * (seconds * 16000 // 251 + 1)
    data = data[:seconds * 16000]
    received = bytearray()
    timestamps = []
    start = time.monotonic()
    with subprocess.Popen([binary, '--paced'], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def send():
            with proc.stdin:
                for i in range(0, len(data), 512):
                    time.sleep(max(0, start + i/16000 - time.monotonic()))
                    proc.stdin.write(data[i:i+512])
                    proc.stdin.flush()
        writer = threading.Thread(target=send, daemon=True)
        writer.start()
        while True:
            block = proc.stdout.read(320)
            if not block:
                break
            timestamps.append((time.monotonic()-start)*1000)
            received.extend(block)
        writer.join()
        print(proc.stderr.read().decode().strip())
        if proc.wait() or received != data or len(timestamps) != seconds*50:
            raise RuntimeError('stream integrity failure')
    intervals = [b-a for a,b in zip(timestamps,timestamps[1:])]
    jitter = sorted(abs(v-20) for v in intervals)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(f'first_ms={timestamps[0]:.2f} last_ms={timestamps[-1]:.2f} '
          f'interval_ms={min(intervals):.2f}..{max(intervals):.2f} '
          f'p99_abs_jitter_ms={jitter[int(.99*len(jitter))]:.2f} '
          f'cpu_s={usage.ru_utime+usage.ru_stime:.4f} native_maxrss={usage.ru_maxrss}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary')
    parser.add_argument('--seconds', type=int, default=60, choices=range(1, 601), metavar='1..600')
    args = parser.parse_args()
    run(args.binary, args.seconds)

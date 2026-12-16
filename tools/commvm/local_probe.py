"""Ten consecutive CommVM captures. No PTT events, retries or audio files."""
import json
from pathlib import Path

from radio_tx import isolated_music, preflight, transport


def run(rt):
    for attempt in range(1, 11):
        metrics = {'attempt': attempt, 'passed': False}
        try:
            with transport(rt, lambda: True) as (profile, command, adb, inject, idle, _, _):
                def ready():
                    return idle() and isolated_music(adb('shell', 'dumpsys audio'))
                preflight(profile, command, adb, inject, ready, metrics)
                metrics['passed'] = True
        finally:
            print(json.dumps(metrics), flush=True)


if __name__ == '__main__':
    run(Path(__file__).resolve().parents[2]/'.ptt-runtime')

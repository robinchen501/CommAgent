"""Validate one isolated RouteProbe window. No raw log retention."""
import re
import sys


def validate(text):
    streams = re.findall(r'Standby:\s*(yes|no)|Sample rate:\s*(\d+)|HAL frame count:\s*(\d+)', text)
    if streams != [('no', '', ''), ('', '8000', ''), ('', '', '160')]:
        raise ValueError('expected one active 8 kHz input with 160 HAL frames')
    marks = [line.split('CommVMInputV1 ')[1].strip() for line in text.splitlines()
             if 'CommVMInputV1 ' in line]
    if marks != ['rate=8000 frames=160 periods=2 size=80 buffer=160']:
        raise ValueError('missing, ambiguous or unexpected PCM configuration')


if __name__ == '__main__':
    validate(sys.stdin.read())
    print('Candidate PCM prepared and active HAL geometry confirmed. Quality untested.')

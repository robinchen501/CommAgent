"""Only modify fresh disposable copies in the current smoke test."""
import mmap
from pathlib import Path
import sys

root = Path(sys.argv[1])
if root.resolve() != Path.cwd()/'isolated-sdk' or not Path('CommVM.avd').is_dir():
    raise ValueError('expected disposable CommVM directory')
key = b'\nro.hardware.audio.tinyalsa.period_size_multiplier=2\n'
for name in ('vendor.img','system.img'):
    path = root/name
    if path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError('not a private image')
    with path.open('r+b') as f, mmap.mmap(f.fileno(),0) as data:
        pos = data.find(key)
        if pos < 0 or data.find(key,pos+1) >= 0:
            raise ValueError('expected unique multiplier')
        data[pos+len(key)-2] = ord('1')
        data.flush()

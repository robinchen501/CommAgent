"""Make a disposable API 35 audio configuration copy. Never edit the SDK image."""
import hashlib
from pathlib import Path
import sys
import subprocess
import mmap

def create(source, dest):
    expected = {
        'system.img': '5d9c9213a36f9034e85719baffba88d0a4b6ab992bbf80fdc7c4dfd21d070597',
        'vendor.img': 'af71ded6307254f8bfa4711c87cbc82f60fe1f31b424ccff20db540639ab460b',
    }
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    subprocess.run(['cp','-c','-n',source,dest],check=True)
    with dest.open('r+b') as f, mmap.mmap(f.fileno(),0) as data:
        if hashlib.sha256(data).hexdigest() != expected[source.name]:
            raise ValueError('unexpected image')
        key = b'\nro.hardware.audio.tinyalsa.period_count=4\n'
        pos = data.find(key)
        if pos < 0 or data.find(key,pos+1) >= 0:
            raise ValueError('expected one audio setting')
        data[pos+len(key)-2] = ord('5')
        data.flush()

if __name__ == '__main__':
    create(Path(sys.argv[1]), Path(sys.argv[2]))

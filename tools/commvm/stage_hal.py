"""Stage a pinned candidate in disposable SDK copies, preserving original ext4 lengths."""
import argparse
import hashlib
import mmap
import subprocess
from pathlib import Path
from dissect.extfs import ExtFS
from image_abi import partition, HAL, ALSA, abi, compare, artifact


def stage(sdk, candidate, digest, dest):
    data = candidate.read_bytes()
    artifact(data, digest)
    dest.mkdir(mode=0o700)
    for name in ('vendor', 'system'):
        path = dest / (name+'.img')
        subprocess.run(['cp','-c','-n',sdk/path.name,path], check=True)
        with path.open('r+b') as f:
            region = partition(f, name)
            fs = ExtFS(region)
            original = fs.get(HAL).open().read()
            compare(abi(original), abi(data), abi(fs.get(ALSA).open().read())[3])
            if not 0 <= len(original)-len(data) <= 16:
                raise ValueError('unsupported size difference')
            padded = data.ljust(len(original), b'\0')
            with mmap.mmap(f.fileno(), 0) as image:
                stream = fs.get(HAL).open()
                cursor = 0
                for block, count in stream.runlist:
                    size = count * stream.block_size
                    chunk = padded[cursor:cursor+size]
                    if block is None:
                        if any(chunk):
                            raise ValueError('candidate needs allocated blocks')
                    else:
                        start = region.offset + block*stream.block_size
                        stop = start + len(chunk)
                        if stop > region.offset+region.size or image[start:stop] != original[cursor:cursor+size]:
                            raise ValueError('extent mismatch')
                        image[start:stop] = chunk
                    cursor += size
                image.flush()
            if ExtFS(region).get(HAL).open().read() != padded:
                raise ValueError('readback failed')
            print(name, hashlib.sha256(padded).hexdigest())
    subprocess.run(['cp','-c','-n',sdk/'encryptionkey.img',dest/'encryptionkey.img'],check=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    for arg in ('sdk','candidate','dest'):
        p.add_argument(arg, type=Path)
    p.add_argument('digest')
    a = p.parse_args()
    stage(a.sdk, a.candidate, a.digest, a.dest)

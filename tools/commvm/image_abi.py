"""Read-only ABI screen for the pinned API 35 SDK. Never loads a shared object."""
import argparse
import hashlib
import io
from pathlib import Path
import struct

from audit import artifact

HAL = '/lib64/hw/android.hardware.audio@7.1-impl.ranchu.so'
ALSA = '/lib64/libtinyalsav2.so'
HASHES = {
    'system': '5d9c9213a36f9034e85719baffba88d0a4b6ab992bbf80fdc7c4dfd21d070597',
    'vendor': 'af71ded6307254f8bfa4711c87cbc82f60fe1f31b424ccff20db540639ab460b',
}


def partition(f, name):
    digest = hashlib.sha256()
    for block in iter(lambda: f.read(4 << 20), b''):
        digest.update(block)
    if digest.hexdigest() != HASHES[name]:
        raise ValueError('unreviewed SDK image: ' + name)
    # Fixed GPT and linear super offsets apply only to these exact hashes.
    from dissect.util.stream import RangeStream
    if name == 'vendor':
        return RangeStream(f, 1048576, 109051904)
    base = 2097152
    f.seek(base + 12288)
    meta = f.read(65536)
    header = struct.unpack_from('<I', meta, 8)[0]
    p, count, stride = struct.unpack_from('<III', meta, 80)
    e, _, size = struct.unpack_from('<III', meta, 92)
    for i in range(count):
        label, _, first, n, _ = struct.unpack_from('<36sIIII', meta, header+p+i*stride)
        if label.rstrip(b'\0') == b'vendor' and n == 1:
            sectors, kind, start, source = struct.unpack_from('<QIQI', meta, header+e+first*size)
            if kind == source == 0:
                return RangeStream(f, base+start*512, sectors*512)
    raise ValueError('unsupported vendor mapping')


def abi(data):
    from elftools.elf.elffile import ELFFile
    elf = ELFFile(io.BytesIO(data))
    dyn = elf.get_section_by_name('.dynamic')
    needed = {t.needed for t in dyn.iter_tags('DT_NEEDED')}
    soname = next(t.soname for t in dyn.iter_tags('DT_SONAME'))
    imports, exports = set(), set()
    for sym in elf.get_section_by_name('.dynsym').iter_symbols():
        if sym['st_shndx'] == 'SHN_UNDEF':
            if sym['st_info']['bind'] == 'STB_GLOBAL':
                imports.add(sym.name)
        elif sym['st_info']['bind'] in ('STB_GLOBAL', 'STB_WEAK') and sym['st_other']['visibility'] in ('STV_DEFAULT', 'STV_PROTECTED'):
            exports.add(sym.name)
    return soname, needed, imports, exports


def compare(stock, candidate, provider):
    soname, deps, required, public = stock
    name, newdeps, imports, exports = candidate
    if name != soname or deps != newdeps or public - exports:
        raise ValueError('review SONAME, dependencies or missing exports')
    extra = imports - required
    if extra - {'pcm_get_buffer_size'} or not extra.issubset(provider):
        raise ValueError('review new required symbols: ' + str(sorted(extra)))
    if 'pcm_get_buffer_size' not in imports:
        raise ValueError('expected buffer query missing')


def main():
    from dissect.extfs import ExtFS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sdk', type=Path)
    parser.add_argument('--candidate', nargs=2, metavar=('FILE', 'SHA256'))
    args = parser.parse_args()
    images = []
    for name in HASHES:
        with (args.sdk / (name+'.img')).open('rb') as f:
            fs = ExtFS(partition(f, name))
            images.append([fs.get(path).open().read() for path in (HAL, ALSA)])
    if images[0] != images[1]:
        raise ValueError('vendor copies differ')
    hal, alsa = images[0]
    stock, provider = abi(hal), abi(alsa)[3]
    print('Both copies match:', hashlib.sha256(hal).hexdigest(), len(hal), len(stock[1]))
    if 'pcm_get_buffer_size' not in provider:
        raise ValueError('missing buffer query provider')
    print('tinyalsa exports buffer query')
    if args.candidate:
        path, digest = args.candidate
        candidate = Path(path).read_bytes()
        artifact(candidate, digest)
        compare(stock, abi(candidate), provider)
        print('Static screen passed. Runtime and sound quality unverified.')


if __name__ == '__main__':
    main()

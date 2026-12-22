"""Fit the reviewed recovery ELF into the stock slot, preserving decoded debug info."""
import hashlib
import io
import lzma
from pathlib import Path
import struct
import sys

SOURCE = 'a7a3d2f5d318796682b0710b35c71526b028fd521e950c1d4467af8d3888cb12'
SLOT = 285824


def fit(data):
    if hashlib.sha256(data).hexdigest() != SOURCE:
        raise ValueError('unexpected recovery build')
    from elftools.elf.elffile import ELFFile
    elf = ELFFile(io.BytesIO(data))
    section = elf.get_section_by_name('.gnu_debugdata')
    start = section['sh_offset']
    table = elf['e_shoff']
    new_table = table - 8
    if (section['sh_flags'] or elf.get_section(elf['e_shnum']-1).name != section.name
            or any(p['p_offset'] + p['p_filesz'] > start for p in elf.iter_segments())
            or any(data[start+section['sh_size']:table])):
        raise ValueError('unexpected debug layout')
    raw = lzma.decompress(section.data())
    packed = lzma.compress(raw, preset=6, check=lzma.CHECK_CRC32)
    if len(packed) > new_table-start:
        raise ValueError('debug data too large')
    out = bytearray(data[:start] + packed.ljust(new_table-start, b'\0') + data[table:])
    # ELF64 little endian e_shoff and final section sh_size.
    struct.pack_into('<Q', out, 40, new_table)
    struct.pack_into('<Q', out, new_table + (elf['e_shnum']-1)*elf['e_shentsize'] + 32, len(packed))
    after = ELFFile(io.BytesIO(out))
    if (len(out) != SLOT or out[:40] != data[:40] or out[48:start] != data[48:start]
            or after.num_sections() != elf.num_sections()
            or lzma.decompress(after.get_section_by_name(section.name).data()) != raw):
        raise ValueError('failed ELF verification')
    for old, new in zip(elf.iter_sections(), after.iter_sections()):
        if old.name != section.name and (old.header != new.header or old.data() != new.data()):
            raise ValueError('section changed: ' + old.name)
    return bytes(out)


if __name__ == '__main__':
    result = fit(Path(sys.argv[1]).read_bytes())
    with Path(sys.argv[2]).open('xb') as f:
        f.write(result)
    print(hashlib.sha256(result).hexdigest())

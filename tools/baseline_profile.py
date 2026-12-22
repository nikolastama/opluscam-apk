"""Make the camera app's bundled start-up profile fit the rebuilt app.

OnePlus ships a baseline profile in the APK (assets/dexopt/baseline.prof and .profm): the methods and
classes used at start-up. service.sh has Android compile just those (speed-profile). The profile
names every dex file by its CRC and every method and class by its number in that dex file. Rebuilding
the app changes all the CRCs and some numbers, and ART ignores a profile whose CRC doesn't match.
This module looks every entry up by name in the original app and writes its number in the rebuilt one.

Formats (AGP and androidx.profileinstaller): .prof is "pro\\0" "010\\0", .profm "prm\\0" "002\\0", each
followed by counts, sizes and one zlib stream.
"""

import struct
import zipfile
import zlib
from pathlib import Path

PROF = 'assets/dexopt/baseline.prof'
PROFM = 'assets/dexopt/baseline.profm'
PROF_MAGIC, PROFM_MAGIC = b'pro\x00010\x00', b'prm\x00002\x00'


class Dex:
    """Type and method names of a dex file, by number."""

    def __init__(self, data):
        def table(at):
            return struct.unpack_from('<II', data, at)

        def string(i):
            at = struct.unpack_from('<I', data, strings + 4 * i)[0]
            while data[at] & 0x80:  # the length, a uleb128
                at += 1
            return data[at + 1 : data.index(0, at + 1)]

        def proto(i):
            _, ret, params = struct.unpack_from('<III', data, protos + 12 * i)
            args = ()
            if params:
                n = struct.unpack_from('<I', data, params)[0]
                args = struct.unpack_from(f'<{n}H', data, params + 4)
            return self.types[ret], tuple(self.types[a] for a in args)

        _, strings = table(0x38)
        n, types = table(0x40)
        self.types = [string(i) for (i,) in struct.iter_unpack('<I', data[types : types + 4 * n])]
        n, protos = table(0x48)
        names = [proto(i) for i in range(n)]
        n, methods = table(0x58)
        self.methods = [
            (self.types[c], string(name), names[p])
            for c, p, name in struct.iter_unpack('<HHI', data[methods : methods + 8 * n])
        ]


def _unpack(data, magic, fmt):
    if data[:8] != magic:
        raise ValueError(f'unknown profile format {data[:8]!r}')
    count, size, packed = struct.unpack_from(fmt, data, 8)
    start = 8 + struct.calcsize(fmt)
    body = zlib.decompress(data[start : start + packed])
    if len(body) != size:
        raise ValueError('profile is cut off')
    return count, body


def _pack(magic, fmt, count, body):
    packed = zlib.compress(body, 9)
    return magic + struct.pack(fmt, count, len(body), len(packed)) + packed


def _from_deltas(data):
    out, last = [], 0
    for (d,) in struct.iter_unpack('<H', data):
        last += d
        out.append(last)
    return out


def _to_deltas(numbers):
    return [b - a for a, b in zip([0, *numbers], numbers, strict=False)]


def read_prof(data):
    """[{key, crc, count, hot, classes, startup, later}] with the numbers of each dex file."""
    count, b = _unpack(data, PROF_MAGIC, '<BII')
    at, out, sizes = 0, [], []
    for _ in range(count):
        klen, nclasses, hot, crc, count = struct.unpack_from('<HHIII', b, at)
        at += 16
        out.append({'key': b[at : at + klen].decode(), 'crc': crc, 'count': count})
        sizes.append((hot, nclasses))
        at += klen
    for d, (hot, nclasses) in zip(out, sizes, strict=True):
        d['hot'], last = [], 0
        for diff, caches in struct.iter_unpack('<HH', b[at : at + hot]):
            if caches:
                raise ValueError('inline caches are not supported')
            last += diff
            d['hot'].append(last)
        at += hot
        d['classes'] = _from_deltas(b[at : at + 2 * nclasses])
        at += 2 * nclasses
        n = d['count']
        bits = int.from_bytes(b[at : at + (2 * n + 7) // 8], 'little')
        at += (2 * n + 7) // 8
        d['startup'] = [i for i in range(n) if bits >> i & 1]
        d['later'] = [i for i in range(n) if bits >> (n + i) & 1]
    if at != len(b):
        raise ValueError('profile has unknown data at the end')
    return out


def write_prof(dexes):
    head, body = b'', b''
    for d in dexes:
        hot = b''.join(struct.pack('<HH', x, 0) for x in _to_deltas(d['hot']))
        key, n = d['key'].encode(), d['count']
        head += struct.pack('<HHIII', len(key), len(d['classes']), len(hot), d['crc'], n) + key
        bits = sum(1 << i for i in d['startup']) | sum(1 << (n + i) for i in d['later'])
        body += hot + struct.pack(f'<{len(d["classes"])}H', *_to_deltas(d['classes']))
        body += bits.to_bytes((2 * n + 7) // 8, 'little')
    return _pack(PROF_MAGIC, '<BII', len(dexes), head + body)


def read_profm(data):
    """[{index, key, types, classes}]"""
    count, b = _unpack(data, PROFM_MAGIC, '<HII')
    at, out = 0, []
    for _ in range(count):
        index, klen = struct.unpack_from('<HH', b, at)
        key = b[at + 4 : at + 4 + klen].decode()
        at += 4 + klen
        types, n = struct.unpack_from('<IH', b, at)
        at += 6
        out.append({'index': index, 'key': key, 'types': types, 'classes': _from_deltas(b[at : at + 2 * n])})
        at += 2 * n
    if at != len(b):
        raise ValueError('profile metadata has unknown data at the end')
    return out


def write_profm(dexes):
    body = b''
    for d in dexes:
        key = d['key'].encode()
        body += struct.pack('<HH', d['index'], len(key)) + key
        body += struct.pack('<IH', d['types'], len(d['classes']))
        body += struct.pack(f'<{len(d["classes"])}H', *_to_deltas(d['classes']))
    return _pack(PROFM_MAGIC, '<HII', len(dexes), body)


def translate(stock, rebuilt):
    """(baseline.prof, baseline.profm, kept, lost) for <rebuilt> from <stock>'s (open zip files).
    Entries whose method or class a patch removed are lost; everything else must be found."""
    prof, meta = read_prof(stock.read(PROF)), read_profm(stock.read(PROFM))
    by_key = {m['key']: m for m in meta}
    kept = lost = 0

    def move(numbers, old, new):
        nonlocal kept, lost
        out = sorted(new[old[i]] for i in numbers if old[i] in new)
        kept += len(out)
        lost += len(numbers) - len(out)
        return out

    for d in prof:
        key = d['key']
        if d['crc'] != stock.getinfo(key).CRC:
            raise ValueError(f"{key}: the profile doesn't belong to the original app")
        old, new = Dex(stock.read(key)), Dex(rebuilt.read(key))
        methods = {m: i for i, m in enumerate(new.methods)}
        types = {t: i for i, t in enumerate(new.types)}
        for what in ('hot', 'startup', 'later'):
            d[what] = move(d[what], old.methods, methods)
        d['classes'] = move(d['classes'], old.types, types)
        d['crc'], d['count'] = rebuilt.getinfo(key).CRC, len(new.methods)
        m = by_key[key]
        m['classes'] = move(m['classes'], old.types, types)
        m['types'] = len(new.types)
    return write_prof(prof), write_profm(meta), kept, lost


def matches(apk):
    """True if every dex file named in the APK's own profile has the CRC the profile expects."""
    with zipfile.ZipFile(apk) as z:
        prof = read_prof(z.read(PROF))
        return bool(prof) and all(d['crc'] == z.getinfo(d['key']).CRC for d in prof)


def update(stock_apk, apk):
    """Put the translated profile into <apk> (before it is signed). Returns (kept, lost)."""
    tmp = Path(f'{apk}.tmp')
    with zipfile.ZipFile(stock_apk) as stock, zipfile.ZipFile(apk) as src:
        prof, profm, kept, lost = translate(stock, src)
        if lost > kept // 100:
            raise ValueError(f'{lost} of {kept + lost} profile entries not found in the rebuilt app')
        with zipfile.ZipFile(tmp, 'w') as out:
            for info in src.infolist():
                data = {PROF: prof, PROFM: profm}.get(info.filename)
                out.writestr(info, src.read(info) if data is None else data, info.compress_type)
    tmp.replace(apk)
    return kept, lost

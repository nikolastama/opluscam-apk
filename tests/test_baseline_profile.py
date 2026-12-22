import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import baseline_profile as B  # noqa: E402


def dex(types, methods):
    """A dex file with just the tables the profile needs. methods: [(type number, name)], all ()V."""
    names = sorted({*types, 'V', *(n for _, n in methods)})
    types = [*types, 'V']
    at = 0x70
    strings, at = at, at + 4 * len(names)
    type_ids, at = at, at + 4 * len(types)
    protos, at = at, at + 12
    method_ids, at = at, at + 8 * len(methods)
    head = bytearray(0x70)
    for where, n, off in (
        (0x38, len(names), strings),
        (0x40, len(types), type_ids),
        (0x48, 1, protos),
        (0x58, len(methods), method_ids),
    ):
        struct.pack_into('<II', head, where, n, off)
    data, offs = b'', []
    for n in names:
        offs.append(at + len(data))
        data += bytes([len(n)]) + n.encode() + b'\0'
    out = bytes(head) + struct.pack(f'<{len(offs)}I', *offs)
    out += b''.join(struct.pack('<I', names.index(t)) for t in types)
    out += struct.pack('<III', names.index('V'), len(types) - 1, 0)
    out += b''.join(struct.pack('<HHI', c, 0, names.index(n)) for c, n in methods)
    return out + data


class BaselineProfile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.stock, self.apk = (Path(self.dir.name) / n for n in ('stock.apk', 'new.apk'))

    def write(self, path, data, prof=None):
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('classes.dex', data)
            z.writestr('other', b'x' * 100, zipfile.ZIP_DEFLATED)
            crc = z.getinfo('classes.dex').CRC
            d = {'key': 'classes.dex', 'crc': crc, 'count': 3, **(prof or {})}
            d = {'hot': [0, 2], 'classes': [1], 'startup': [2], 'later': [0, 1], **d}
            z.writestr(B.PROF, B.write_prof([d]))
            z.writestr(
                B.PROFM, B.write_profm([{'index': 0, 'key': 'classes.dex', 'types': 3, 'classes': [1]}])
            )

    def test_round_trip(self):
        d = [{'key': 'classes.dex', 'crc': 5, 'count': 9, 'hot': [1, 8], 'classes': [0, 7]}]
        d[0].update(startup=[0, 8], later=[3])
        self.assertEqual(B.read_prof(B.write_prof(d)), d)
        m = [{'index': 3, 'key': 'classes4.dex', 'types': 70000, 'classes': [2, 9]}]
        self.assertEqual(B.read_profm(B.write_profm(m)), m)

    def test_entries_follow_their_names(self):
        self.write(self.stock, dex(['A', 'C'], [(0, 'a'), (0, 'b'), (1, 'c')]))
        # a patch added class B and method "a0": every later number moves
        new = dex(['A', 'B', 'C'], [(0, 'a'), (0, 'a0'), (0, 'b'), (2, 'c')])
        self.write(self.apk, new, {'crc': 1})
        self.assertFalse(B.matches(self.apk))
        self.assertEqual(B.update(self.stock, self.apk), (7, 0))
        self.assertTrue(B.matches(self.apk))
        with zipfile.ZipFile(self.apk) as z:
            (d,) = B.read_prof(z.read(B.PROF))
            (m,) = B.read_profm(z.read(B.PROFM))
            self.assertEqual(z.read('other'), b'x' * 100)
            self.assertEqual(len(z.namelist()), 4)
        self.assertEqual((d['hot'], d['classes'], d['startup'], d['later']), ([0, 3], [2], [3], [0, 2]))
        self.assertEqual((d['count'], m['types'], m['classes']), (4, 4, [2]))

    def test_a_profile_that_no_longer_fits_stops_the_build(self):
        self.write(self.stock, dex(['A', 'C'], [(0, 'a'), (0, 'b'), (1, 'c')]))
        self.write(self.apk, dex(['X', 'Y'], [(0, 'q'), (0, 'r'), (1, 's')]))
        with self.assertRaises(ValueError):
            B.update(self.stock, self.apk)

    def test_wrong_original_app_is_refused(self):
        self.write(self.stock, dex(['A', 'C'], [(0, 'a'), (0, 'b'), (1, 'c')]), {'crc': 1})
        self.write(self.apk, dex(['A', 'C'], [(0, 'a'), (0, 'b'), (1, 'c')]))
        with self.assertRaises(ValueError):
            B.update(self.stock, self.apk)


if __name__ == '__main__':
    unittest.main()

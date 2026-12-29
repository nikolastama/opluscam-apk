"""tools/apk/device_test.py: what counts as a complete file, and what is read from the phone's screen."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools/apk'))
import device_test as D  # noqa: E402

XMP = b'http://ns.adobe.com/xap/1.0/\0'


def part(marker, body):
    return b'\xff' + bytes([marker]) + struct.pack('>H', len(body) + 2) + body


def picture(width, height, extra=b''):
    frame = struct.pack('>BHH', 8, height, width) + b'\3'
    return b'\xff\xd8' + extra + part(0xDB, b'\0' + b'\2' * 64) + part(0xC0, frame) + b'\xff\xda\0\2data\xff\xd9'


def photo_with_map(told=0):
    gain = picture(10, 20)

    def head(offset, size):
        xmp = XMP + f'<Container:Item Item:Semantic="GainMap" Item:Length="{len(gain) + told}"/>'.encode()
        lists = b'MM\0*' + struct.pack('>IH', 8, 1) + struct.pack('>HHII', 0xB002, 7, 32, 26) + bytes(4)
        return part(0xE1, xmp) + part(0xE2, b'MPF\0' + lists + struct.pack('>IIII', 0, size, 0, 0) + struct.pack('>IIII', 0, len(gain), offset, 0))

    size = len(picture(100, 200, head(0, 0)))
    base = 2 + len(head(0, 0)) - (26 + 32)
    return picture(100, 200, head(size - base, size)) + gain


class Files(unittest.TestCase):
    def test_photo(self):
        d = photo_with_map()
        found = D.jpeg(d + b'more')
        self.assertEqual((found['width'], found['height'], found['quantisation']), (100, 200, 2))
        self.assertEqual((found['map']['width'], found['map']['height']), (10, 20))
        self.assertNotIn('map', D.jpeg(picture(3, 4)))

    def test_broken_photos(self):
        d = photo_with_map()
        thumbnail = part(0xE1, b'Exif' + picture(1, 1))
        for bad in (d[:-5], b'', b'\xff\xd8\xff\xda', photo_with_map(told=1), picture(3, 4, thumbnail)[:-2]):
            with tempfile.TemporaryDirectory() as folder:
                p = Path(folder) / 'x.jpg'
                p.write_bytes(bad)
                good, words = D.check(p)
            self.assertFalse(good, words)

    def test_video(self):
        def box(name, body):
            return struct.pack('>I4s', len(body) + 8, name) + body

        header = box(b'mvhd', bytes(12) + struct.pack('>II', 1000, 2500))
        d = box(b'ftyp', b'isom') + box(b'mdat', b'x' * 9) + box(b'moov', header)
        self.assertEqual(D.video(d)['seconds'], 2.5)
        self.assertRaises(ValueError, D.video, d[:-3])
        self.assertRaises(ValueError, D.video, box(b'ftyp', b'isom') + box(b'mdat', b'x'))


class Screen(unittest.TestCase):
    def test_words_and_places(self):
        xml = ('<node text="NIGHT" content-desc="" bounds="[0,10][100,30]"/><node text="" content-desc="&quot;Shutter&quot; button" '
               'bounds="[500,2000][700,2200]"/><node text="gone" content-desc="" bounds="[0,0][0,0]"/>')
        found = list(D.items(xml))
        self.assertEqual(found[0], ('NIGHT', 50, 20))
        self.assertEqual(len(found), 2)
        self.assertRegex(found[1][0], D.SHUTTER)


if __name__ == '__main__':
    unittest.main()

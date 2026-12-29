#!/usr/bin/env python3
"""Go through every mode of the installed camera on a phone, take a photo or video in each, and check the files.

    python3 tools/apk/device_test.py --out out/device            # everything the camera offers
    python3 tools/apk/device_test.py --out out/device PHOTO NIGHT

The phone: connected with adb, unlocked, in English, the camera opened once before (permissions, gallery app).
It is best to point it at a scene with some light. The test taps only while the camera is in front, and stops
otherwise. It leaves the photos and videos on the phone and copies them to --out, with a table (matrix.md) and
the log of each mode. A pass means: the camera went on running and wrote a file that is complete. How good the
picture is has to be seen: compare_photos.py helps with that.
"""

import argparse
import datetime
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

APP = 'dev.opluscam.app'
START = f'am start -W -n {APP}/com.oplus.camera.Camera'
FILES = f'/sdcard/Android/data/{APP}/files'
SHUTTER = re.compile(r'shutter|video recording button', re.I)
# modes that run until the second tap on the shutter, and for how many seconds
RECORDS = {'VIDEO': 5, 'PRO VIDEO': 5, 'SLO-MO': 4, 'TIME-LAPSE': 12, 'DUAL-VIEW VIDEO': 5, 'PANO': 6, 'MOVIE': 5}
WAIT = {'NIGHT': 12, 'LONG EXPOSURE': 14, 'HI-RES': 14, 'MASTER': 10}
STRIP = ('MASTER', 'VIDEO', 'PHOTO', 'PORTRAIT', 'TEXT')
CRASH = re.compile(r'FATAL EXCEPTION|Fatal signal|onConfigureFailed|onSessionConfigureFail|CAMERA_ERROR')


# ---------------------------------------------------------------- files


def segments(d, at=0):
    """(marker, start, end) of a JPEG file's parts up to the picture's data"""
    if d[at : at + 2] != b'\xff\xd8':
        raise ValueError('not a JPEG file')
    i = at + 2
    while d[i] == 0xFF and d[i + 1] != 0xDA:
        size = struct.unpack_from('>H', d, i + 2)[0]
        yield d[i + 1], i + 4, i + 2 + size
        i += 2 + size


def jpeg(d, at=0):
    """what a photo has: size, quality tables' mean, gain map; raises ValueError for a broken file"""
    out, end = {}, at
    for marker, start, end in segments(d, at):
        body = d[start:end]
        if marker in (0xC0, 0xC1, 0xC2):
            out['height'], out['width'] = struct.unpack_from('>HH', body, 1)
        elif marker == 0xDB and 'quantisation' not in out:
            out['quantisation'] = sum(body[1:65]) / 64
        elif marker == 0xE1 and body.startswith(b'http://ns.adobe.com/xap/1.0/\0'):
            if m := re.search(rb'Item:Semantic="GainMap"[^>]*Item:Length="(\d+)"', body):
                out['map_length'] = int(m[1])
            if m := re.search(rb'hdrgm:GainMapMax="([\d.]+)"', body):
                out['map_most'] = float(m[1])
        elif marker == 0xE2 and body.startswith(b'MPF\0'):
            out['images'] = list(pictures(body[4:], start + 4))
    if 'width' not in out:
        raise ValueError('no picture in the file')
    if d.find(b'\xff\xd9', end) < 0:
        raise ValueError('the picture is cut off')
    if len(images := out.get('images', [])) > 1:
        # the second picture: the gain map, exactly where the list says
        start, size = images[1]
        # OnePlus's camera leaves some room behind the end of the map
        if start + size > len(d) or b'\xff\xd9' not in d[start : start + size]:
            raise ValueError('the gain map is cut off')
        out['map'] = jpeg(d[start : start + size])
        if out.get('map_length', size) != size:
            raise ValueError('two sizes for the gain map')
    elif 'map_length' in out:
        raise ValueError('a gain map without its place')
    return out


def pictures(d, base):
    """(start, size) of each picture in the list of a file with several (CIPA DC-007)"""
    order = '>' if d[:2] == b'MM' else '<'
    at = struct.unpack_from(order + 'I', d, 4)[0]
    for i in range(struct.unpack_from(order + 'H', d, at)[0]):
        tag, _, count, value = struct.unpack_from(order + 'HHII', d, at + 2 + 12 * i)
        if tag == 0xB002:
            for k in range(count // 16):
                size, offset = struct.unpack_from(order + 'II', d, value + 16 * k + 4)
                yield (base + offset if offset else 0), size


def boxes(d, start=0, end=None):
    """name -> (start, end) of the parts of an MP4 file"""
    out, end = {}, len(d) if end is None else end
    while start + 8 <= end:
        size, name = struct.unpack_from('>I4s', d, start)
        head = 8
        if size == 1:
            size, head = struct.unpack_from('>Q', d, start + 8)[0], 16
        size = size or end - start
        if size < head or start + size > end:
            raise ValueError(f'the video is cut off in {name!r}')
        out[name.decode('latin-1')] = start + head, start + size
        start += size
    return out


def video(d):
    """a video's length in seconds; raises ValueError for a broken file"""
    top = boxes(d)
    if 'moov' not in top or 'mdat' not in top:
        raise ValueError('the video was never finished')
    at = boxes(d, *top['moov'])['mvhd'][0]
    scale, length = struct.unpack_from('>IQ', d, at + 20) if d[at] else struct.unpack_from('>II', d, at + 12)
    if not length:
        raise ValueError('the video is empty')
    return {'seconds': length / scale}


def check(path):
    """(good, words for the table)"""
    d = path.read_bytes()
    try:
        if path.suffix.lower() in ('.mp4', '.mov'):
            return True, f"{video(d)['seconds']:.1f} s"
        if path.suffix.lower() in ('.jpg', '.jpeg'):
            i = jpeg(d)
            more = f", gain map {i['map']['width']}x{i['map']['height']}" if 'map' in i else ', no gain map'
            return True, f"{i['width']}x{i['height']}{more}, {len(d) >> 10} KB"
        if path.suffix.lower() == '.dng':
            return d[:4] in (b'II*\0', b'MM\0*'), f'raw, {len(d) >> 20} MB'
        return len(d) > 0, f'{path.suffix}, {len(d) >> 10} KB, not looked into'
    except (ValueError, IndexError, KeyError, struct.error) as e:
        return False, f'broken file: {e}'


# ---------------------------------------------------------------- phone


class Phone:
    def __init__(self, adb, serial=None):
        self.adb = [adb, *(('-s', serial) if serial else ())]

    def run(self, *args):
        return subprocess.run([*self.adb, *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=120)

    def shell(self, command):
        return self.run('shell', command).stdout.decode('utf-8', 'replace').replace('\r', '')

    def in_front(self):
        return any(APP in line for line in self.shell('dumpsys window').splitlines() if 'mCurrentFocus' in line)

    def items(self):
        """(words, x, y) of everything with a text on the screen"""
        self.shell('uiautomator dump /data/local/tmp/ui.xml')
        return list(items(self.shell('cat /data/local/tmp/ui.xml')))

    def tap(self, x, y, wait=1.5):
        if not self.in_front():
            sys.exit('the camera is not in front any more: stopped')
        self.shell(f'input tap {x} {y}')
        time.sleep(wait)

    def tap_on(self, words, wait=1.5):
        """whether there was something with exactly these words"""
        for text, x, y in self.items():
            if any(re.fullmatch(rf'{re.escape(words)}( mode,.*)?', part.strip(), re.I) for part in text.split('|')):
                self.tap(x, y, wait)
                return True
        return False

    def files(self):
        out = set()
        for kind in ('images', 'video'):
            rows = self.shell(f'content query --uri content://media/external/{kind}/media --projection _data '
                              f"--where \"owner_package_name='{APP}'\"")
            out |= set(re.findall(r'_data=(.+)', rows))
        return out


def items(xml):
    for node in re.findall(r'<node [^>]*>', xml):
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', node))
        text = ' | '.join(x for x in (a.get('text'), a.get('content-desc')) if x)
        if text and (box := re.findall(r'\d+', a.get('bounds', ''))):
            x1, y1, x2, y2 = map(int, box)
            if x2 > x1 and y2 > y1:
                yield text, (x1 + x2) // 2, (y1 + y2) // 2


def start(phone):
    phone.shell(f'am force-stop {APP}; input keyevent KEYCODE_WAKEUP; {START}')
    time.sleep(3)
    if not phone.in_front():
        sys.exit('the camera does not come to the front: is the phone unlocked?')


def more_modes(phone):
    """names on the page behind MORE: in capitals, like every mode's"""
    start(phone)
    if not phone.tap_on('MORE', 2):
        return []
    names = [part.strip() for text, _, _ in phone.items() for part in text.split('|')]
    return [n for n in dict.fromkeys(names) if re.fullmatch(r"[A-Z0-9][A-Z0-9 °'-]{2,}", n) and n not in (*STRIP, 'MORE', 'ARRANGE')]


def test(phone, mode, out):
    """a row of the table: mode, result, notes"""
    start(phone)
    phone.shell('logcat -c')
    if mode not in STRIP and not phone.tap_on('MORE', 2) or not phone.tap_on(mode, 4):
        return mode, 'not found', ''
    before = phone.files()
    shutter = next(((x, y) for text, x, y in phone.items() if SHUTTER.search(text)), None)
    if not shutter:
        return mode, 'no shutter', ''
    phone.tap(*shutter, RECORDS.get(mode, WAIT.get(mode, 6)))
    if mode in RECORDS:
        phone.tap(*shutter, 6)
    alive = bool(phone.shell(f'pidof {APP}').strip())
    phone.shell('input keyevent KEYCODE_HOME')  # the camera finishes some photos only now
    time.sleep(4)
    log = phone.shell('logcat -d')
    (out / f'{mode}.log').write_text(log, encoding='utf-8')
    made, good, notes = sorted(phone.files() - before), True, []
    for path in made:
        here = out / f'{mode} {Path(path).name}'
        phone.run('pull', path, str(here))
        fine, words = check(here) if here.is_file() else (False, 'gone')
        good &= fine
        notes.append(words)
    own = {p for p in re.findall(rf'Start proc (\d+):{re.escape(APP)}/', log)}
    crashes = [line for line in log.splitlines() if CRASH.search(line) and (APP in line or 'pluscam' in line or
               (line.split()[2:3] or [''])[0] in own)]
    notes += [f'log: {line[33:150]}' for line in crashes[:2]]
    if not alive or any('FATAL' in line or 'Fatal' in line for line in crashes):
        return mode, 'CRASH', '; '.join(notes)
    if mode in RECORDS and mode != 'PANO' and not any(p.lower().endswith(('.mp4', '.mov')) for p in made):
        return mode, 'FAIL', '; '.join(['no video', *notes])
    return mode, 'pass' if made and good and not crashes else 'FAIL', '; '.join(notes) or 'no file'


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('modes', nargs='*', help='as the camera names them, e.g. PHOTO "SLO-MO"; all if left out')
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--adb', default='adb')
    ap.add_argument('--serial')
    args = ap.parse_args()
    phone = Phone(args.adb, args.serial)
    args.out.mkdir(parents=True, exist_ok=True)
    build = phone.shell('getprop ro.build.fingerprint').strip()
    if not build or APP not in phone.shell(f'pm path {APP}'):
        sys.exit('no phone, or the camera is not installed on it')
    version = re.search(r'versionName=(\S+)', phone.shell(f'dumpsys package {APP}'))
    rows = []
    for mode in args.modes or [*STRIP, *more_modes(phone)]:
        rows.append(test(phone, mode, args.out))
        print(*rows[-1], sep=' | ', flush=True)
    table = [f'# {build}', '', f'OplusCam {version[1] if version else "?"}, {datetime.date.today()}', '',
             '| Mode | Result | Files |', '| --- | --- | --- |', *(f'| {" | ".join(r)} |' for r in rows)]
    (args.out / 'matrix.md').write_text('\n'.join(table) + '\n', encoding='utf-8')
    sys.exit(any(r[1] != 'pass' for r in rows))


if __name__ == '__main__':
    main()

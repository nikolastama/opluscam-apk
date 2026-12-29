"""Make OnePlus's camera libraries loadable from an ordinary app (no root, no /odm files).

An app may only load libraries from its own folder and a short public list, so every other library
that the camera needs is bundled. Two things in the binaries then have to change:

- android_load_sphal_library() looks in the vendor folders. It takes the same arguments as dlopen(),
  which finds the bundled copies, so the import is renamed (and libvndksupport.so with it, which an
  app can't load). android_get_exported_namespace(name) becomes getenv(name): both take a name and
  return a pointer, and "not found" is the answer that callers handle by loading normally.
- Files are read from /odm/etc/camera. That text is as long as /proc/self/fd/0, so it is replaced in
  place; the app points file descriptor 0 (unused: /dev/null) at its own copy of the folder. In the
  same way /odm/lib64 (some names are put together at run time) and the DSP's /odm/lib/rfsa/adsp
  become descriptors 1 and 2, through /dev/fd, which is short enough. /data/vendor/camera, where the
  engine keeps compiled GPU programs, becomes a folder below descriptor 0. split_folder() finds the
  places where the compiler has put half of a path into an instruction.

The last functions change what the engine does: portraits with one lens, raw photos (DNG) without a
value that the driver keeps from ordinary apps, long exposures made of colour images.
"""

import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app_blobs as A  # noqa: E402

# libraries every app may load: the NDK's, and the vendor's list (/vendor/etc/public.libraries.txt)
NDK = set(
    'libc.so libm.so libdl.so liblog.so libEGL.so libGLESv1_CM.so libGLESv2.so libGLESv3.so libandroid.so '
    'libjnigraphics.so libmediandk.so libnativewindow.so libz.so libvulkan.so libOpenSLES.so libaaudio.so '
    'libcamera2ndk.so libsync.so libneuralnetworks.so libbinder_ndk.so libicu.so libamidi.so libstdc++.so '
    'libnativehelper.so'.split()
)
PUBLIC_VENDOR = set('libadsprpc.so libcdsprpc.so libsdsprpc.so libfastcvopt.so libOpenCL.so'.split())
PUBLIC = NDK | PUBLIC_VENDOR
# need the framework's own copy of libandroid_runtime/libhwui, which a second copy can't replace
PLATFORM_ONLY = {'libandroid_runtime.so', 'libhwui.so'}

ISP = 'libport_isp.so'  # not longer than the names it stands for

STOCK_NAME, APP_NAME = b'com.oplus.camera', b'dev.opluscam.app'  # code_patches.NAME
assert len(STOCK_NAME) == len(APP_NAME)
DATA_OLD, DATA_NEW = b'/odm/etc/camera', b'/proc/self/fd/0'
assert len(DATA_OLD) == len(DATA_NEW)
LIB64 = b'/odm/lib64', b'/dev/fd/1/'
VENDOR_DATA = b'/data/vendor/camera'
FOLDERS = {
    LIB64[0]: LIB64[1],
    b'/odm/lib/rfsa/adsp': b'/dev/fd/2/'.ljust(18, b'/'),
    # where the engine keeps compiled GPU programs; Port.java makes the folder
    VENDOR_DATA: b'/proc/self/fd/0/var',
}
assert all(len(a) == len(b) for a, b in FOLDERS.items())
RENAMES = {
    b'android_load_sphal_library': b'dlopen',
    b'android_unload_sphal_library': b'dlclose',
    b'android_get_exported_namespace': b'getenv',
    b'libvndksupport.so': b'libdl.so',
    b'libdl_android.so': b'libdl.so',
}
# C++ support functions that Android's libc and libstdc++ export
LIBC_CXX = {'__cxa_atexit', '__cxa_finalize', '__cxa_thread_atexit_impl', '__cxa_guard_acquire', '__cxa_guard_release'}
LIBC_CXX |= {'__cxa_pure_virtual', '_Znwm', '_Znam', '_ZdlPv', '_ZdaPv', '_ZnwmRKSt9nothrow_t', '_ZnamRKSt9nothrow_t'}
DT_NEEDED, SHT_DYNSYM, SHT_VERSYM = 1, 11, 0x6FFFFFFF


_seen = {}


def elf(d):
    """as _elf(), remembering the answer (the libraries are 1 GB together)"""
    if id(d) not in _seen:
        _seen[id(d)] = (d, _elf(d))  # keeping d keeps its id from being used again
    return _seen[id(d)][1]


def _elf(d):
    """needed libraries, imported (name, weak) and exported names of a 64-bit ELF file"""
    if d[:5] != b'\x7fELF\x02':
        return None
    s = A._sections(d)
    dyn = [x for x in s if x['type'] == A.SHT_DYNAMIC]
    if not dyn:
        return [], set(), set()
    y = dyn[0]
    st = s[y['link']]['off']
    need = [
        A._cstr(d, st + v)
        for t, v in struct.iter_unpack('<qQ', d[y['off'] : y['off'] + y['size']])
        if t == DT_NEEDED
    ]
    imports, exports = set(), set()
    for x in s:
        if x['type'] != SHT_DYNSYM:
            continue
        so = s[x['link']]['off']
        for i in range(1, x['size'] // 24):
            nm, info, _, sec = struct.unpack_from('<IBBH', d, x['off'] + 24 * i)
            if nm:
                n = A._cstr(d, so + nm)
                (imports.add((n, info >> 4 == 2)) if sec == 0 else exports.add(n))
    return need, imports, exports


def convert(d):
    """the same file with vendor-only library loading and /odm paths redirected"""
    if d[:5] != b'\x7fELF\x02':
        return d
    d = bytearray(d)
    s = A._sections(bytes(d))
    syms = [x for x in s if x['type'] == SHT_DYNSYM]
    if syms:
        x = syms[0]
        so, size = s[x['link']]['off'], s[x['link']]['size']
        renamed = set()
        for old, new in RENAMES.items():
            at = bytes(d[so : so + size]).find(b'\0' + old + b'\0')
            if at >= 0:
                p = so + at + 1
                d[p : p + len(old)] = new.ljust(len(old), b'\0')
                renamed.add(at + 1)
        ver = [v for v in s if v['type'] == SHT_VERSYM]
        for i in range(1, x['size'] // 24):
            nm, _, _, sec = struct.unpack_from('<IBBH', d, x['off'] + 24 * i)
            if nm in renamed and sec == 0 and ver:
                struct.pack_into('<H', d, ver[0]['off'] + 2 * i, 1)  # no version: libdl's default
    d = bytes(d).replace(DATA_OLD, DATA_NEW)

    def leaf(m):
        return m.group(1).ljust(len(m.group(0)), b'\0')

    # patterns start with plain text: Python then finds candidates many times faster
    # what stands before a path can be a table of numbers instead of the end of another text
    d = re.sub(rb'/(?:odm|vendor|system_ext)/lib64/(?<!/system/vendor/lib64/)(?:camera/)?(lib[\w.+@-]+\.so)(?=\0)', leaf, d)
    d = split_folder(d)[0]
    for old, new in FOLDERS.items():
        d = re.sub(old + rb'(?<![\w/.-]' + old + rb')(?=[/;\0])', new, d)
    # the app's own folders
    for folder in (b'/data/data/', b'data/data/', b'/data/user/0/', b'/Android/data/'):
        d = d.replace(folder + STOCK_NAME, folder + APP_NAME)
    return d


def _segments(d):
    """(file offset, address, size) of the parts of an ELF file that are loaded"""
    at, n = struct.unpack_from('<Q', d, 0x20)[0], struct.unpack_from('<H', d, 0x38)[0]
    heads = (struct.unpack_from('<IIQQQQ', d, at + 56 * i) for i in range(n))
    return [(off, addr, size) for kind, _, off, addr, _, size in heads if kind == 1]


def split_folder(d):
    """A compiler can copy "/odm/lib64" as eight characters from the text and "64" from an instruction, so
    the changed text needs the changed instruction: (new bytes, number of places)"""
    old, new = LIB64
    parts = _segments(d)

    def address(offset):
        return next((a + offset - o for o, a, size in parts if o <= offset < o + size), None)

    texts = {address(m.start()) for m in re.finditer(old, d)}
    out, n = bytearray(d), 0
    # movz w<reg>, #"64"
    for m in re.finditer(rb'[\xc0-\xde]\x86\x86\x52', d):
        here = m.start()
        if here % 4 or address(here) is None:
            continue
        page, near = {}, False
        for at in range(max(0, here - 120), min(len(d) - 3, here + 80), 4):
            w = struct.unpack_from('<I', d, at)[0]
            to, base, imm = w & 31, w >> 5 & 31, w >> 10 & 0xFFF
            if w & 0x9F000000 == 0x90000000:  # adrp
                pages = (w >> 5 & 0x7FFFF) << 2 | w >> 29 & 3
                page[to] = ((address(at) or 0) >> 12 << 12) + ((pages - (pages >> 20 << 21)) << 12)
            elif base in page and w & 0xFFC00000 == 0xF9400000:  # ldr x, [page, #imm]
                near |= page[base] + 8 * imm in texts
            elif base in page and w & 0xFFC00000 == 0x91000000:  # add x, page, #imm
                near |= page[base] + imm in texts
        if near:
            struct.pack_into('<I', out, here, 0x52800000 | int.from_bytes(new[8:], 'little') << 5 | d[here] & 31)
            n += 1
    return bytes(out), n


def one_lens_portrait(d):
    """libAlgoProcess.so's getAPSCapMode("portrait", lens) gives 3, the front camera's one-lens blur, for
    lens 1 and else 2, which waits for the frame of a second lens: Portrait gets 3 for every lens"""
    # cmp w21, #1; b.ne <other modes>; mov w0, #3
    d, n = re.subn(rb'(\xbf\x06\x00\x71)...\x54(?=\x60\x00\x80\x52)', lambda m: m[1] + b'\x1f\x20\x03\xd5', d, flags=re.S)  # nop
    if n != 1:
        raise ValueError(f'{n} places that choose the kind of portrait')
    return d


def optional_tone_curve(d):
    """libAlgoProcess.so's DNG writer gives up without android.sensor.profileToneCurve, a value DNG doesn't
    need and that the driver leaves out for ordinary apps: go on without it (both copies of the profile)"""
    def go_on(m):  # cbz w0, <next value> becomes b <next value>
        off = int.from_bytes(m[2], 'little') >> 5 & 0x7ffff
        return m[1] + (0x14000000 | (off - (off >> 18 << 19)) & 0x3ffffff).to_bytes(4, 'little')
    # mov w1, #0xc6fc; mov w4, <profile>; bl addEntry; cbz w0
    d, n = re.subn(rb'(\x81\xdf\x98\x52(?:\xe4\x03\x1f\x2a|\x24\x00\x80\x52)...[\x94-\x97])([\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\x34)', go_on, d, flags=re.S)
    if n != 2:
        raise ValueError(f'{n} places that write the tone curve')
    return d


def colour_long_exposure(d):
    """libAlgoInterface.so merges a long exposure with a library for raw images, and shows its preview with
    one for colour images: the photo is made of colour images here, so it gets the preview's library"""
    def jump(m):  # b.ne <preview's part> becomes b <preview's part>
        off = int.from_bytes(m[2], 'little') >> 5 & 0x7ffff
        return m[1] + (0x14000000 | (off - (off >> 18 << 19)) & 0x3ffffff).to_bytes(4, 'little')

    for what, pat, new in (
        # ldrb w1, [x19, #capture]; bl loadLib  ->  mov w1, #0
        ('library', rb'\x61\x92\x4b\x39(?=...[\x94-\x97])', b'\xe1\x03\x1f\x2a'),
        # ldrb w8, [x19, #capture]; cmp w8, #1; b.ne; ...; mov x0, x19; mov x1, x20
        ('input', rb'(\x68\x92\x4b\x39\x1f\x05\x00\x71)(...\x54)(?=\xe0\x03\x13\xaa\xe1\x03\x14\xaa)', jump),
        # ldrb w9, [x19, #capture]; ldr w8, [x19, #frames]; ...; cmp w9, #1; b.ne
        ('process', rb'(\x69\x92\x4b\x39\x68\xea\x42\xb9.{8}\x3f\x05\x00\x71)(...\x54)', jump),
        # cset w5, gt; ...; and w4, w22, #1; bl processPreview, which skips the last image  ->  mov w4, #0
        ('last image', rb'(?<=\xe5\xd7\x9f\x1a.{4})\xc4\x02\x00\x12(?=...[\x94-\x97]\x68\x92\x4b\x39)', b'\xe4\x03\x1f\x2a'),
    ):
        d, n = re.subn(pat, new if callable(new) else lambda m: new, d, flags=re.S)
        if n != 1:
            raise ValueError(f'{n} places that choose the {what} of a long exposure')
    return d


# functions of the engine that isp/ has instead: one asks for a system service, only to see whether there is one;
# one says whether that service encodes JPEG files, or the engine itself; the last (image.cpp) says whether a picture
# has red or blue first, where the engine's own knows only ColorOS's allocator
OWN = ('_ZN6vendor3qti8hardware6camera13offlinecamera14implementation19OfflineCameraClient'
       '36OfflineCameraClientGetMapperInstanceEv', '_ZN7android13isHWJpegCodecEPNS_15AlgoProcessDataEi', 'camApsBufferGetPixelFormat')


def own_image_processor(d):
    """libAlgoProcess.so asks a camera service to work on images, which Android allows only the system's
    camera app. It gets the port's own one, with the same interface, from isp/ instead"""
    d = needs(d, 'vendor.qti.hardware.camera.offlinecamera-V2-ndk.so', ISP)
    if lost := [f for f in OWN if f not in elf(d)[2]]:
        raise ValueError(f'no function {lost}')
    return own_functions(d)


# Android's function for the planes of a buffer: with Qualcomm's own formats ColorOS tells them all, other ROMs only
# the first. isp/image.cpp evens that out.
LOCKS = {'AHardwareBuffer_lockPlanes': 'PHardwareBuffer_lockPlanes'}


def own_functions(d):
    """The functions in OWN and LOCKS come from isp/, for libraries that need ISP; nothing changes where that is
    so already"""
    if ISP not in elf(d)[0]:
        raise ValueError(f"it doesn't need {ISP}")
    for function in OWN:
        if function in elf(d)[2]:
            d = imported(d, function)
    return renamed_imports(d, LOCKS)


def renamed_imports(d, names):
    """`d` imports the functions of the new names, from any library"""
    s = A._sections(d)
    x = next(x for x in s if x['type'] == SHT_DYNSYM)
    text, versions = s[x['link']]['off'], next((v['off'] for v in s if v['type'] == SHT_VERSYM), None)
    out = bytearray(d)
    for i in range(1, x['size'] // 24):
        name, _, _, section = struct.unpack_from('<IBBH', d, x['off'] + 24 * i)
        for old, new in names.items():
            if section == 0 and d.startswith(old.encode() + b'\0', text + name):
                assert len(old) == len(new)
                if d[text + name - 1]:
                    raise ValueError(f'{old} is part of another name')
                out[text + name : text + name + len(new)] = new.encode()
                if versions:
                    struct.pack_into('<H', out, versions + 2 * i, 1)
    return bytes(out)


def own_graphic_buffer(d):
    """libsharebuffer_impl.so gets isp/graphicbuffer.cpp instead of Android's internal libui.so"""
    return own_functions(needs(needs(d, 'libdmabufheap.so', ISP), 'libui.so', 'libdl.so'))


def needs(d, old, new):
    """`d` needs library `new`, which stands for `old`"""
    a, b = b'\0' + old.encode() + b'\0', b'\0' + new.encode() + b'\0'
    if d.count(a) != 1:
        raise ValueError(f'{d.count(a)} places that name {old}')
    return d.replace(a, b.ljust(len(a), b'\0'))


def imported(d, function):
    """`d` no longer uses its own `function`, but the one of a library that it needs"""
    d = bytearray(d)
    s = A._sections(bytes(d))
    x = next(x for x in s if x['type'] == SHT_DYNSYM)
    names = s[x['link']]['off']
    for i in range(1, x['size'] // 24):
        at = x['off'] + 24 * i
        name, _, _, section = struct.unpack_from('<IBBH', d, at)
        if section and d.startswith(function.encode() + b'\0', names + name):
            struct.pack_into('<HQQ', d, at + 6, 0, 0, 0)
            return bytes(d)
    raise ValueError(f'no function {function}')


def lib_names(libs):
    """Android's installer unpacks only files called lib*.so, and none with an "@" in the name:
    (libraries, {accepted name: real name}), same length, changed wherever a library names another"""
    names = {}
    for old in [n for n in libs if not n.startswith('lib') or '@' in n]:
        new = (old if old.startswith('lib') else 'lib' + old[3:]).replace('@', '_')
        libs, _ = rename(libs, old, new)
        names[new] = old
    return libs, names


def rename(libs, old, new):
    """give library `old` another name of the same length, in its file name and wherever it is named"""
    assert len(old) == len(new) and new not in libs
    o = re.escape(old.encode())
    pat = re.compile(o + rb'(?<![\w.+-]' + o + rb')(?=\0)')
    users = [n for n, d in libs.items() if old.encode() in d and pat.search(d)]
    out = {new if n == old else n: pat.sub(new.encode(), d) if n in users else d for n, d in libs.items()}
    return out, sorted(users)


def named(d):
    """the libraries that a file names in its text"""
    names = set()
    for m in re.finditer(rb'\.so[\0;]', d):
        name = re.search(rb'(?<![\w.+@%-])(?:lib|com\.)[\w.+@-]*$', d[max(0, m.start() - 80) : m.start()])
        if name:
            names.add(name.group().decode() + '.so')
    return names


def without(libs, drop):
    """`libs` without those in `drop` and without the ones that only these lead to"""
    names = {n: named(d) & libs.keys() for n, d in libs.items()}

    def reached(start):
        seen, queue = set(), list(start)
        while queue:
            n = queue.pop()
            if n not in seen:
                seen.add(n)
                queue += names[n] - drop
        return seen

    keep = reached(libs.keys() - reached(drop & libs.keys()))
    return {n: d for n, d in libs.items() if n in keep}


def opened_by_name(libs, folders):
    """libraries that `libs` name in their text (for dlopen) and that exist in `folders`"""
    names = set().union(*map(named, libs.values()))
    out = {}
    for n in sorted(names - set(libs) - PUBLIC):
        p = next((f / n for f in folders if (f / n).is_file()), None)
        if p:
            out[n] = convert(p.read_bytes())
    return out


def closure(libs, folders, skip=PUBLIC):
    """`libs` (name -> bytes) and what they need from the ROM dump"""
    got, queue = dict(libs), list(libs)
    while queue:
        user = queue.pop()
        info = elf(got[user])
        for n in info[0] if info else []:
            if n in skip or n in got:
                continue
            p = next((f / n for f in folders if (f / n).is_file()), None)
            if p:
                got[n] = convert(p.read_bytes())
                queue.append(n)
    return got


def unresolved(libs):
    """name -> C++ functions it imports that nothing it loads provides

    Plain C names are left out: most come from Android's public libraries, which the dump lacks.
    """
    info = {n: elf(d) or ([], set(), set()) for n, d in libs.items()}
    out = {}
    for n, (_, imports, _) in info.items():
        seen, queue = set(), [n]
        while queue:
            k = queue.pop()
            if k not in seen:
                seen.add(k)
                queue += info[k][0] if k in info else []
        have = set().union(*(info[k][2] for k in seen if k in info))
        have |= LIBC_CXX if 'libstdc++.so' in seen else {s for s in LIBC_CXX if s.startswith('__cxa_')}
        lost = sorted(s for s, weak in imports if not weak and s.startswith(('_Z', '__cxa_')) and s not in have)
        if lost:
            out[n] = lost
    return out


def unloadable(libs, skip=PUBLIC):
    """names in `libs` that can't load: something they need, directly or not, isn't there"""
    info = {n: elf(d) for n, d in libs.items()}
    bad = set(unresolved(libs))
    while True:
        new = {n for n, i in info.items() if i and n not in bad and any(k in bad or (k not in info and k not in skip) for k in i[0])}
        if not new:
            return bad
        bad |= new

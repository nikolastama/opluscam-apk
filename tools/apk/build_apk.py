#!/usr/bin/env python3
"""EXPERIMENTAL: build OnePlus's camera as one ordinary APK: no root, no module, nothing flashed.

    python3 tools/apk/build_apk.py --dump <dump root> --out out/apk --apktool apktool.jar \
        --sdk <android sdk> --keystore test.jks --ks-alias test

With `--base <earlier APK>` instead of --dump and --apktool, only the port's own parts (src/ and isp/) are
built anew and the rest comes from that APK: no firmware needed, but changes to the other steps have no effect.

The keystore password is read from OPLUS_CAMERA_KS_PASS. How the APK works and what it can't do is in
docs/APK.md. Steps:

    code_patches.py   the app's and SDK's code
    guard.py          calls that Android may refuse
    native.py         the engine's libraries
    src/              the port's own classes
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE / 'lab')]
import app_blobs as A  # noqa: E402
import build_module as M  # noqa: E402
import code_patches as C  # noqa: E402
import guard as G  # noqa: E402
import native as N  # noqa: E402
import patches as P  # noqa: E402
import probe  # noqa: E402

LIB = 'lib/arm64-v8a/'
DATE = (1981, 1, 1, 1, 1, 2)
# without these there is no OnePlus processing at all
ENGINE = ('libAlgoInterface.so', 'libAlgoProcess.so', 'libAPSClient-cmd-jni.so')
# DSP programs of other parts of the phone (sound)
NOT_CAMERA_DSP = ('lhdc_', 'nlc_', 'libktveffect', 'libtfadsp')
# QNN's recorder for debugging; nothing names it
DEBUG_LIBS = ('libQnnSaver.so',)
# steps that this port never runs, with their models: Hi-Res and Long exposure from raw frames (Photo.java),
# depth from two lenses (Portrait.java)
UNUSED_LIBS = {
    'libOPAlgoCamHybridRaw.so', 'libhybridraw_tuningparams.so', 'libremosaic_wrapper.so',
    'libarcsoft_long_exposure_capture.so',
    'libarcsoft_dualcam_bokeh_image.so', 'libarcsoft_dualcam_bokeh_preview.so', 'libarcsoft_dualcam_bokeh_api.so',
    'libhyperlapse.so',
}
UNUSED_DATA = (
    'hybridraw_models/',
    'livephoto_coverenhancer/',  # the Gallery's, see app_blobs.txt
)


# ---------------------------------------------------------------- code


def patch_code(args, dump, sdk, work):
    """the patched app, SDK and framework classes -> app.apk, sdk.jar, stubs.jar"""
    port = [C.own_name, C.sdk_name, C.resource_names, C.data_paths]
    app = [f for f in M.APP_PATCHES if f is not P.camera_drop_embedded_libs]

    parts = {
        'stubs': (REPO / 'prebuilt/oplus-camera-stubs.jar', [*M.STUBS_PATCHES, C.natives_without_library]),
        'sdk': (M.src(dump, M.SDK_SRC), [
            *M.SDK_PATCHES, C.own_paths, C.sdk_name, C.data_paths, C.calls_to_other_apps, C.readable_log,
            C.offered_streams, C.full_size_streams, C.driver_operation, C.helper_streams, C.stream_formats,
            C.ten_bit_readers,
            C.one_lens_portrait, C.photo_plan, C.raw_results, C.hdr_sessions, C.raw_colours, C.photo_streams, C.no_statistics,
            C.driver_flash, C.plain_time_lapse, C.high_speed_readers,
            *([probe.probe_calls] if args.probe else []),
        ]),
        'app': (M.src(dump, M.APK_SRC), [
            *app, *port, C.vendor_data, C.refused_calls, C.hdr_photos, C.any_gallery, C.no_embedded_gallery, C.plain_live_photo,
            C.live_photo_ends_at_the_tap, C.live_photo_preview, C.work_files, C.no_statistics, C.no_scanner_app,
            C.slow_motion_rates, C.driver_flash, C.plain_time_lapse, C.calls_to_other_apps, C.readable_log, C.manifest,
        ]),
    }

    def decode(name):
        M.run(*M.JAVA, '-jar', args.apktool, 'd', '-f', '-o', work / name, parts[name][0])
        for f in parts[name][1]:
            print(f'  {name}: {f.__name__}: {f(work / name)}')

    def assemble(name):
        M.run(*M.JAVA, '-jar', args.apktool, 'b', work / name, '-o', work / CODE[name])

    with cf.ThreadPoolExecutor(3) as ex:
        list(ex.map(decode, parts))
        print('  sdk:', C.drop_shadowed(work / 'sdk', work / 'stubs'), 'unused')
        print('  app:', C.drop_shadowed(work / 'app', work / 'stubs', work / 'sdk'), 'unused')
        # the bundled framework classes count as Android: they pass its errors on
        api, ours = G.Api(platform(sdk)), G.class_names(work / 'sdk', work / 'app')
        for name in ('sdk', 'app'):
            print(f'  {name}: missing classes:', G.widen(work / name))
            print(f'  {name}: guard:', G.guard(work / name, api, ours))
        list(ex.map(assemble, parts))


def newest(folders):
    return max(folders, key=lambda p: [int(x) for x in re.findall(r'\d+', p.name)])


def platform(sdk):
    return newest((sdk / 'platforms').glob('android-*'))


CODE = {'stubs': 'stubs.jar', 'sdk': 'sdk.jar', 'app': 'app.apk'}


def compile_port(sdk, work, lab=False):
    """the port's own classes as a dex file; lab: with the probe"""
    android = platform(sdk) / 'android.jar'
    tools = newest((sdk / 'build-tools').iterdir())
    classes, out = work / 'classes', work / 'portdex'
    out.mkdir()
    M.run(
        shutil.which('javac') or 'javac', '-nowarn', '-XDignore.symbol.file', '-source', '17', '-target', '17',
        '-encoding', 'utf-8', '-cp', android, '-sourcepath', HERE / 'stubs', '-d', classes,
        *sorted((HERE / 'src').rglob('*.java')), *(sorted((HERE / 'lab').rglob('*.java')) if lab else ()),
    )
    M.run(
        'java', '-cp', tools / 'lib/d8.jar', 'com.android.tools.r8.D8', '--release', '--min-api', '34',
        '--lib', android, '--classpath', classes, '--output', out, *sorted((classes / C.PORT).glob('*.class')),
    )
    return (out / 'classes.dex').read_bytes()


# ---------------------------------------------------------------- libraries


def engine_files(dump, work):
    """copies of the engine's own files (app_blobs.txt), with the module's fixes"""
    blobs = work / 'blobs'
    for r in A.paths():
        (blobs / r).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(M.src(dump, r), blobs / r)
    # not REPLACE_NEEDED: that is for LineageOS's library versions, here OnePlus's own come along
    A.REPLACE_NEEDED.clear()
    for r in A.fixups():
        print(f'  {r}: {", ".join(A.fix(r, blobs / r))}')
    return blobs


def app_libraries(dump, work):
    """the camera app's libraries and the bridges between the SDK and the engine"""
    libs = work / 'libs'
    libs.mkdir()
    for s, d, _ in json.loads((HERE.parent / 'selection.json').read_text()):
        if s not in M.SKIP and d not in M.SKIP and d.endswith('.so') and '/lib64/' in d:
            shutil.copyfile(M.src(dump, s), libs / Path(d).name)
    P.apsclient_force_java_heif(libs / 'libAPSClient-cmd-jni.so')
    with zipfile.ZipFile(M.src(dump, M.APK_SRC)) as z:
        for n in z.namelist():
            if n.startswith(LIB) and n.endswith('.so'):
                (libs / Path(n).name).write_bytes(z.read(n))
    return sorted(libs.iterdir())


# what isp/ is linked with: the camera service's interface and Android's own libraries
ISP_NEEDS = (
    'vendor/lib64/vendor.qti.hardware.camera.offlinecamera-V2-ndk.so',
    *(f'system/system/lib64/{n}.so' for n in ('libdmabufheap', 'libutils', 'libc++')),
)


def compile_isp(sdk, dump, work, sources=HERE / 'isp'):
    """the port's own image processor (isp/): the library's bytes

    It is built against the C++ runtime of Android itself, which the engine uses: the NDK's headers fit it
    once they have its namespace."""
    tools = next((newest((sdk / 'ndk').iterdir()) / 'toolchains/llvm/prebuilt').iterdir())
    headers = tools / 'sysroot/usr/include/c++/v1'
    own = work / 'cxx'
    own.mkdir(exist_ok=True)
    site = (headers / '__config_site').read_text().replace('_LIBCPP_ABI_NAMESPACE __ndk1', '_LIBCPP_ABI_NAMESPACE __1')
    (own / '__config_site').write_text(site)
    out = work / N.ISP
    M.run(
        tools / f'bin/clang++{".exe" if os.name == "nt" else ""}', '--target=aarch64-linux-android35', '-std=c++20',
        '-O3', '-fno-rtti', '-Wall', '-Wextra', '-Werror', '-fPIC', '-shared', '-fvisibility=hidden', '-s', '-nostdinc++',
        '-isystem', own, '-isystem', headers, '-nostdlib++', f'-Wl,-soname,{N.ISP}', '-Wl,--no-undefined',
        '-Wl,--allow-shlib-undefined', '-Wl,-z,max-page-size=16384', '-I', sources, *sorted(sources.glob('*.cpp')),
        '-Wl,--no-as-needed', *(dump / n for n in ISP_NEEDS), '-Wl,--as-needed',
        '-lbinder_ndk', '-lnativewindow', '-lEGL', '-llog',
        '-o', out,
    )
    return out.read_bytes()


def libraries(dump, app, engine, isp):
    """every native library of the APK: name -> bytes, {name in the APK: real name}, names left out"""
    app = {p.name: N.convert(p.read_bytes()) for p in app}
    engine = {p.name: N.convert(p.read_bytes()) for p in engine}
    engine['libAlgoProcess.so'] = N.own_image_processor(
        N.optional_tone_curve(N.one_lens_portrait(engine['libAlgoProcess.so'])))
    engine[N.ISP] = isp
    engine['libAlgoInterface.so'] = N.colour_long_exposure(engine['libAlgoInterface.so'])
    # different libraries of one name, which on a ROM sit in different folders
    engine, users = N.rename(engine, 'libwatermark_photo.so', 'libwatermark_engin.so')
    print(f"  engine's libwatermark_photo.so renamed in {' '.join(users)}")
    # two versions; the ROM's own has every function of the camera app's
    engine['libODNN.so'] = N.convert((dump / 'odm/lib64/libODNN.so').read_bytes())
    libs = {**app, **engine}
    # the camera app's libmpbase.so has functions the others lack
    libs['libmpbase.so'] = app['libmpbase.so']
    byname = [dump / f for f in ('odm/lib64', 'system_ext/lib64')]
    for p in byname[0].glob('libQnn*.so'):
        if p.name not in DEBUG_LIBS:
            libs[p.name] = N.convert(p.read_bytes())
    new = libs
    while more := {n: d for n, d in N.opened_by_name(new, byname).items() if n not in libs}:
        libs.update(more)
        new = more
    libs['libsharebuffer_impl.so'] = N.own_graphic_buffer(libs['libsharebuffer_impl.so'])
    before = set(libs)
    libs = N.without(libs, UNUSED_LIBS)
    print(f'  unused, left out: {" ".join(sorted(before - set(libs)))}')
    # Android's own copies first, and its C++ runtime instead of the older one that the camera app
    # carries: all of these share one namespace in an app, and the engine needs the newer functions
    folders = [dump / f for f in ('system/system/lib64', 'system_ext/lib64', 'odm/lib64', 'vendor/lib64')]
    libs['libc++.so'] = (folders[0] / 'libc++.so').read_bytes()
    platform = {n for n, d in libs.items() if N.PLATFORM_ONLY & set(N.closure({n: d}, folders))}
    every = N.closure({n: d for n, d in libs.items() if n not in platform}, folders)
    bad = N.unloadable(every)
    use, queue = set(), [n for n in libs if n not in platform | bad]
    while queue:
        n = queue.pop()
        if n not in use:
            use.add(n)
            queue += [k for k in (N.elf(every[n]) or ([],))[0] if k in every]
    lost = sorted((platform | bad) & set(libs))
    if need := set(ENGINE) - use:
        raise ValueError(f"the engine can't load: {sorted(need)}")
    out, names = N.lib_names({n: every[n] for n in sorted(use)})
    if still := N.unloadable(out):
        raise ValueError(f"can't load: {sorted(still)}")
    return out, names, lost


# ---------------------------------------------------------------- data


def data_files(dump, blobs):
    """(path below the app's files folder, file) of everything the camera reads below
    /odm/etc/camera, the white balance tables and the DSP's programs"""
    # the ROM's own files there are needed too: the app sees only its copy of the folder
    base = 'odm/etc/camera/'
    out = {}
    root = next(r for r in (dump / 'odm/odm/etc/camera', dump / 'odm/etc/camera') if r.is_dir())
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and not rel.startswith(UNUSED_DATA):
            out[base + rel] = p
    for r in A.paths():
        if r.startswith(base) and not r.removeprefix(base).startswith(UNUSED_DATA):
            out[r] = blobs / r
    for p in (dump / 'odm/lib/rfsa/adsp').iterdir():
        if not p.name.startswith(NOT_CAMERA_DSP):
            out[f'odm/lib/rfsa/adsp/{p.name}'] = p
    for p in (dump / 'odm/lib64/camera').iterdir():  # read by libAlgoInterface
        if p.name.startswith(('awb_parameter_', 'AIAWB_')):
            out[f'odm/lib64/camera/{p.name}'] = p
    return sorted(out.items())


# these stand for several cameras
GROUPS = {
    'rear_sat': ('rear_main', 'rear_wide', 'rear_tele'),
    'rear_dual_sat': ('rear_main', 'rear_wide'),
}
# MASTER, Hi-Res and Long exposure: here the camera driver develops the photos, see Photo.java
DRIVER_CASES = ('professional_', 'ai_high_pixel_', 'long_exposure_')
RAW_STREAMS = {'raw_output', 'raw16_output', 'capture_raw', 'capture_raw_mfnr'}
IMAGE_STREAMS = {'capture', 'capture_yuv'}
# see image_streams()
REFUSED = {'capture_meta', 'preview_in_preview', 'capture_raw10_dol', 'capture_raw_dol', 'capture_raw10_fullsize'}
# of these, the ones with two exposures: `--probe streams` asks for them
TWO_EXPOSURES = {'capture_raw10_dol', 'capture_raw_dol'}
# Portrait: these measure depth for the picture of `rear_main`, see Portrait.java
DEPTH_CAMERAS = {'rear_wide', 'rear_ultra_wide', 'rear_wide_master'}


def image_streams(case, streams, two_exposures=False):
    """One mode's streams without those that an ordinary app can't use.

    `capture_meta`: in this private stream the driver hands OnePlus's own app the settings of each photo
    frame. An ordinary app gets it without time stamps, so the photo engine would wait for ever. Without the
    stream, the camera SDK takes the settings from Android's CaptureResult.
    `preview_in_preview`: the window with an overview at high zoom. The driver gives an ordinary app no images
    for it, and never finishes a photo after they were asked for.
    The raw streams with two exposures or with every pixel of the sensor: for the system's camera only.

    Where the driver develops the photos, each camera gets an image stream instead of raw ones.

    two_exposures: only for the probe (lab/), and only where the engine merges raw frames."""
    wanted = TWO_EXPOSURES if two_exposures and not case.startswith((*DRIVER_CASES, 'portrait_')) else set()
    pairs = [pair for stream in streams for pair in stream.items() if stream.keys().isdisjoint(REFUSED - wanted)]
    # a raw stream of the whole zoom range shows the main camera only: one for each camera
    pairs = [(kind, one) for kind, camera in pairs
             for one in (GROUPS.get(camera, (camera,)) if kind in ('raw_output', 'raw16_output') else (camera,))]
    if case.startswith('portrait_'):
        pairs = [pair for pair in pairs if pair[1] not in DEPTH_CAMERAS]
    if case.startswith(DRIVER_CASES):
        # the raw files (DNG) of MASTER stay
        raw = RAW_STREAMS - {'raw16_output'} if case.startswith('professional_') else RAW_STREAMS
        served = {camera for kind, camera in pairs if kind in IMAGE_STREAMS}
        cameras = [one for kind, camera in pairs if kind in RAW_STREAMS for one in GROUPS.get(camera, (camera,))]
        pairs = [pair for pair in pairs if pair[0] not in raw]
        pairs += [('capture_yuv', camera) for camera in dict.fromkeys(cameras) if camera not in served]
    return [{kind: camera} for kind, camera in pairs]


def stream_config(d, two_exposures=False):
    """OnePlus's list of streams for each camera mode, changed by image_streams()"""
    text = d.decode('utf-8')
    head, name, rest = text.partition('"usecase_info"')
    end = re.search(r'\n\s*\}', rest).start()
    cases, n = re.subn(
        r'"(\w+)"\s*:\s*(\[[^\]]*\])',
        lambda m: f'"{m[1]}":{json.dumps(image_streams(m[1], json.loads(m[2]), two_exposures))}',
        rest[:end],
    )
    text = head + name + cases + rest[end:]
    # Portrait with one lens, see Portrait.java
    text, lenses = re.subn(r'("mode_cameraType_sensor_number"\s*:\s*)\{[^}]*\}[^\n]*\n\s*\}', r'\1{}', text)
    if n != len(json.loads(text)['usecase_info']) or 'capture_meta":' in cases or lenses != 1:
        raise ValueError('the lists of streams look different')
    if two_exposures and not any(f'"{kind}"' in cases for kind in TWO_EXPOSURES):
        raise ValueError('no mode has a stream with two exposures: the probe would test nothing')
    return text.encode('utf-8')


def master_tones(d):
    """Master's settings without its look and its output curve.

    They turn the flat picture that the driver gives to OnePlus's own app into a normal one. The
    port's picture is normal already. Saturation, contrast, warmth and vignette stay."""
    text, n = re.subn(rb'(?m)^(LMT|ODT)( *= )1', rb'\g<1>\g<2>0', d)
    if n != 4:
        raise ValueError(f"{n} switches in Master's settings")
    return text


def data_bytes(p, two_exposures=False):
    d = p.read_bytes()
    if p.name in ('SimTool_Master.ini', 'SimTool_Photo_Master.ini'):
        return master_tones(d)
    if p.name == 'camera_unit_config':
        return stream_config(d, two_exposures)
    # DSP programs are signed, so they stay as they are
    return N.convert(d) if p.suffix == '.so' and 'rfsa' not in p.parts else d


def package(native, names, data, two_exposures=False):
    """({file below lib/: bytes}, the list that Port.link() reads)

    Android's installer unpacks lib/*.so, so the data files go there too, as lib<content>.so: no
    unpacking by the app, and equal files are stored once.
    """
    files, links = dict(native), []
    links += [(n, f'odm/lib64/{names.get(n, n)}') for n in native]
    for path, p in data:
        d = data_bytes(p, two_exposures)
        n = f'lib_{hashlib.sha256(d).hexdigest()[:16]}.so'
        files[n] = d
        links.append((n, path))
    links.sort(key=lambda x: (x[1].rpartition('/')[0], x[1]))
    if clash := {p for _, p in links if sum(q == p for _, q in links) > 1}:
        raise ValueError(f'two files at {clash}')
    if odd := [n for n in files if not re.fullmatch(r'lib[\w.+=,-]+\.so', n, re.A)]:
        raise ValueError(f"Android wouldn't unpack {odd}")
    return files, ''.join(f'{n}\t{p}\n' for n, p in links).encode()


# ---------------------------------------------------------------- the APK


def deflate(item):
    name, data = item
    c = zlib.compressobj(9, zlib.DEFLATED, -15, 9)
    z = c.compress(data) + c.flush()
    if len(z) >= len(data):
        return name, zipfile.ZIP_STORED, zlib.crc32(data), len(data), data
    return name, zipfile.ZIP_DEFLATED, zlib.crc32(data), len(data), z


def append(z, i, data):
    """a file that is compressed already"""
    z.fp.seek(z.start_dir)
    i.header_offset = z.fp.tell()
    z.fp.write(i.FileHeader(False))
    z.fp.write(data)
    z.start_dir = z.fp.tell()
    z.filelist.append(i)
    z.NameToInfo[i.filename] = i
    z._didModify = True


def add_entries(z, items):
    """append files to an open zip, compressing on several cores (zipfile itself uses one)"""
    have = set(z.namelist())
    with cf.ProcessPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as ex:
        for name, method, crc, size, data in ex.map(deflate, items, chunksize=1):
            if name in have:
                raise ValueError(f'{name} is already in the APK')
            i = zipfile.ZipInfo(name, DATE)
            i.compress_type, i.CRC, i.file_size, i.compress_size = method, crc, size, len(data)
            i.external_attr = 0o644 << 16
            append(z, i, data)


def dex_files(work, port_dex):
    """all code in the order in which Android searches it: the parts that are shared libraries on a
    ROM come before the app, as they do there"""

    def number(n):
        return int(re.sub(r'\D', '', n) or 1)

    for part in CODE.values():
        with zipfile.ZipFile(work / part) as z:
            for n in sorted((x for x in z.namelist() if re.fullmatch(r'classes\d*\.dex', x)), key=number):
                yield z.read(n)
    yield port_dex


def assemble(work, port_dex, files, links):
    apk = work / 'unsigned.apk'
    with zipfile.ZipFile(work / 'app.apk') as src, zipfile.ZipFile(apk, 'w') as dst:
        for i in src.infolist():
            # libraries come from `files`; the start-up profile doesn't match these dex files
            if not i.filename.startswith(('lib/', 'assets/dexopt/')) and not re.fullmatch(r'classes\d*\.dex', i.filename):
                dst.writestr(i, src.read(i), i.compress_type, 9)
        code = ((f'classes{"" if k == 1 else k}.dex', d) for k, d in enumerate(dex_files(work, port_dex), 1))
        add_entries(dst, code)
        add_entries(dst, [('assets/port_files', links)])
        add_entries(dst, ((LIB + n, files[n]) for n in sorted(files)))
    return apk


def copy_entry(src, i, dst):
    """one file from a zip to another, without unpacking it"""
    src.fp.seek(i.header_offset + 26)
    src.fp.seek(sum(struct.unpack('<HH', src.fp.read(4))), os.SEEK_CUR)
    data = src.fp.read(i.compress_size)
    new = zipfile.ZipInfo(i.filename, DATE)
    new.compress_type, new.CRC, new.file_size, new.compress_size = i.compress_type, i.CRC, i.file_size, len(data)
    new.external_attr = i.external_attr
    append(dst, new, data)


def port_dex_name(z):
    """the APK's file with the port's own classes: the last one, see dex_files()"""
    last = max((n for n in z.namelist() if re.fullmatch(r'classes\d*\.dex', n)), key=lambda n: int(re.sub(r'\D', '', n) or 1))
    if f'L{C.PORT}/PortFactory;'.encode() not in z.read(last):
        raise ValueError(f"{last} doesn't have the port's classes: not an APK of this project")
    return last


def rebuild(sdk, base, work):
    """an earlier APK with the port's own code built anew"""
    port_dex = compile_port(sdk, work)
    apk = work / 'unsigned.apk'
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(apk, 'w') as dst:
        # the app's own code still has the stock camera's folder: src/ and that code don't fit together
        old = N.VENDOR_DATA + b'_process/'
        if any(old in src.read(n) for n in src.namelist() if re.fullmatch(r'classes\d*\.dex', n)):
            raise ValueError(f'{base} is from before vendor_data() in code_patches.py: build it from the firmware once')
        if any(probe.PROBE.encode() in src.read(n) for n in src.namelist() if re.fullmatch(r'classes\d*\.dex', n)):
            raise ValueError(f'{base} is a build with the probe: nothing else may be made from it')
        # the same libraries as from the firmware, under the names that Android unpacks
        names = dict(reversed(x.split('\t')) for x in src.read('assets/port_files').decode().splitlines())
        for n in ISP_NEEDS:
            (work / n).parent.mkdir(parents=True, exist_ok=True)
            (work / n).write_bytes(src.read(LIB + names[f'odm/lib64/{Path(n).name}']))
        new = {port_dex_name(src): port_dex, LIB + N.ISP: compile_isp(sdk, work, work)}
        new |= {n: N.own_functions(src.read(n)) for n in (LIB + 'libAlgoProcess.so', LIB + 'libsharebuffer_impl.so')}
        for i in src.infolist():
            if i.filename not in new:
                copy_entry(src, i, dst)
        add_entries(dst, new.items())
    return apk


def sign(args, sdk, apk, final):
    tools = newest((sdk / 'build-tools').iterdir())
    aligned = apk.with_name('aligned.apk')
    M.run(tools / f'zipalign{".exe" if os.name == "nt" else ""}', '-f', '4', apk, aligned)
    signer = ('java', '-Xmx6g', '-jar', tools / 'lib/apksigner.jar')
    M.run(
        *signer, 'sign', '--ks', args.keystore, '--ks-key-alias', args.ks_alias,
        '--ks-pass', 'env:OPLUS_CAMERA_KS_PASS', '--v1-signing-enabled', 'false',
        '--v4-signing-enabled', 'false', '--out', final, aligned,
    )
    M.run(*signer, 'verify', '--min-sdk-version', str(C.MIN_SDK), final)
    aligned.unlink()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    for a in ('out', 'sdk', 'keystore'):
        ap.add_argument('--' + a, type=Path, required=True)
    for a in ('dump', 'apktool'):
        ap.add_argument('--' + a, type=Path)
    ap.add_argument('--base', type=Path, help="an earlier APK: build only the port's own parts anew, without firmware")
    ap.add_argument('--ks-alias', required=True)
    ap.add_argument('--keep-code', action='store_true', help='reuse the patched app and SDK of the last run')
    ap.add_argument('--no-apk', action='store_true', help='stop before the APK is put together')
    ap.add_argument('--probe', choices=('tags', 'streams'),
                    help='LAB ONLY, not for release: with the probe of lab/README.md; streams: also ask for raw frames with two exposures')
    args = ap.parse_args()
    if args.probe and args.base:
        ap.error('--probe changes the SDK: it needs --dump')
    if not args.no_apk and not os.environ.get('OPLUS_CAMERA_KS_PASS'):
        ap.error('set the keystore password in OPLUS_CAMERA_KS_PASS')
    out, sdk, args.keystore = args.out.resolve(), args.sdk.resolve(), args.keystore.resolve()
    final = out / (f'OplusCam-LAB-probe-{args.probe}.apk' if args.probe else 'OplusCam-experimental.apk')
    if args.base:
        # a folder of its own: work/ may hold the only copy of the patched app
        work = out / 'rebuild'
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        apk = rebuild(sdk, args.base.resolve(), work)
        if not args.no_apk:
            sign(args, sdk, apk, final)
            print(f'done: {final} ({final.stat().st_size >> 20} MB)')
        return
    if not args.dump or not args.apktool:
        ap.error('--dump and --apktool, or --base')
    dump, args.apktool = args.dump.resolve(), args.apktool.resolve()
    # a folder of its own: --keep-code must never put the probe's code into an ordinary APK
    work = out / ('work-probe' if args.probe else 'work')
    if args.keep_code and not all((work / c).is_file() for c in CODE.values()):
        ap.error('--keep-code: no finished code from an earlier run')
    for old in work.iterdir() if work.is_dir() else ():
        if not (args.keep_code and old.name in CODE.values()):
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    work.mkdir(parents=True, exist_ok=True)

    print('[1/4] code')
    port_dex = compile_port(sdk, work, lab=bool(args.probe))
    if not args.keep_code:
        patch_code(args, dump, sdk, work)

    print('[2/4] libraries')
    blobs = engine_files(dump, work)
    native, names, lost = libraries(
        dump, app_libraries(dump, work), sorted((blobs / 'odm/lib64').glob('*.so')), compile_isp(sdk, dump, work))
    print(f'  {len(native)} libraries; left out, they need Android internals: {" ".join(lost)}')

    print('[3/4] data')
    files, links = package(native, names, data_files(dump, blobs), args.probe == 'streams')
    print(f'  {links.count(10)} files, {len(files)} different, {sum(map(len, files.values())) >> 20} MB')
    if args.no_apk:
        return

    print('[4/4] APK')
    sign(args, sdk, assemble(work, port_dex, files, links), final)
    print(f'done: {final} ({final.stat().st_size >> 20} MB)')


if __name__ == '__main__':
    main()

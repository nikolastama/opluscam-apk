"""tools/apk: the changes that turn the camera into an ordinary app."""

import re
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'tools/apk'), str(ROOT / 'tools')]
import build_apk as B  # noqa: E402
import code_patches as C  # noqa: E402
import guard as G  # noqa: E402
import native as N  # noqa: E402
import probe  # noqa: E402

MANIFEST = """<manifest package="com.oplus.camera"><permission android:name="com.oplus.camera.permission.X"/>
<queries><provider android:authorities="com.another.app"/></queries>
<provider android:authorities="com.oplus.camera.entry;com.other.shared"/></manifest>"""


class Tree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'AndroidManifest.xml').write_text(MANIFEST)

    def smali(self, path, text):
        p = self.root / 'smali' / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, newline='\n')
        return p


class Names(Tree):
    def test_app_gets_its_own_name_and_the_sdk_keeps_the_stock_one(self):
        code = (
            'const-string v0, "com.oplus.camera"\n'
            'const-string v1, "content://com.oplus.camera.entry/a?b=c"\n'
            'const-string v2, "com.other.shared"\n'
            'const-string v2, "content://com.another.app/x"\n'
            'const-string v3, "com.oplus.camera.feature.zoom"\n'
            'const-string v4, "/data/data/com.oplus.camera/files"\n'
        )
        app, sdk = self.smali('vh/a.smali', code), self.smali('com/oplus/ocs/b.smali', code)
        C.own_name(self.root)
        self.assertEqual(
            re.findall('"(.*)"', app.read_text()),
            [
                'dev.opluscam.app',
                'content://dev.opluscam.app.entry/a?b=c',
                'dev.opluscam.app.com.other.shared',
                'content://com.another.app/x',
                'com.oplus.camera.feature.zoom',
                '/data/data/dev.opluscam.app/files',
            ],
        )
        self.assertIn('"com.oplus.camera"', sdk.read_text())

    def test_comparisons_accept_both_names(self):
        cmp = 'invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n'
        get = 'invoke-virtual {p0}, Landroid/content/Context;->getPackageName()Ljava/lang/String;\n'
        p = self.smali('com/oplus/ocs/a.smali', f'const-string v0, "com.oplus.camera"\n\n{cmp}{get}')
        other = self.smali('b.smali', f'const-string v0, "com.oplus.camera"\nconst-string v0, "x"\n{cmp}{get}')
        C.sdk_name(self.root)
        self.assertIn('Port;->samePackage(', p.read_text())
        self.assertIn('Port;->sdkPackageName(', p.read_text())
        self.assertNotIn('Port;->', other.read_text())

    def test_native_paths_keep_their_length(self):
        old = b'\0/data/data/com.oplus.camera/x\0com.oplus.camera.key\0/odm/lib64\0/odm/etc/camera/a\0/system/odm/lib64\0'
        d = N.convert(b'\x7fELF\x01' + old)
        self.assertEqual(d, b'\x7fELF\x01' + old, '32-bit files are not touched')
        self.assertEqual(len(N.STOCK_NAME), len(N.APP_NAME))
        self.assertEqual(C.NAME.encode(), N.APP_NAME)


class Smali(Tree):
    def test_data_paths_in_lists(self):
        p = self.smali('a.smali', 'const-string v0, "/odm/lib64;/odm/lib/rfsa/adsp"\nconst-string v1, "/odm/etc/camera/x"\n')
        C.data_paths(self.root)
        self.assertEqual(
            re.findall('"(.*)"', p.read_text()),
            ['/proc/self/fd/1;/proc/self/fd/2', '/proc/self/fd/0/x'],
        )

    def test_vendor_data_has_the_same_names_in_java_and_native_code(self):
        p = self.smali('a.smali', 'const-string v0, "/data/vendor/camera_process/0/a.json"\nconst-string v1, "/data/vendor/camera"\n'
                       'const-string v2, "/data/vendor/cameras"\n.field static h:Ljava/lang/String; = "/data/vendor/camera_process/0/"\n')
        C.vendor_data(self.root)
        self.assertEqual(
            re.findall('"(.*)"', p.read_text()), ['/proc/self/fd/0/var_process/0/a.json', '/proc/self/fd/0/var', '/data/vendor/cameras', '/proc/self/fd/0/var_process/0/'])
        self.assertIn('"etc/camera/var_process"', (ROOT / 'tools/apk/src' / C.PORT / 'Port.java').read_text('utf-8'))

    def test_refused_settings_writes(self):
        r = 'Landroid/content/ContentResolver;Ljava/lang/String;'
        p = self.smali(
            'a.smali',
            f'invoke-static {{p0, p1, p2, p3}}, Landroid/provider/Settings$Secure;->putIntForUser({r}II)Z\n'
            f'invoke-static {{p0, p1, p2}}, Landroid/provider/Settings$Global;->putString({r}Ljava/lang/String;)Z\n'
            'invoke-static {v0, v1}, Lcom/oplus/wrapper/os/SystemProperties;->set(Ljava/lang/String;Ljava/lang/String;)V\n',
        )
        C.refused_calls(self.root)
        self.assertEqual(
            re.findall(r'Safe;->(\S+)', p.read_text()),
            [
                f'putIntSecure({r}II)Z',
                f'putStringGlobal({r}Ljava/lang/String;)Z',
                'setProperty(Ljava/lang/String;Ljava/lang/String;)V',
            ],
        )

    def test_calls_to_other_apps_only_where_nothing_catches(self):
        call = 'invoke-virtual {p0, p1}, Landroid/content/Context;->startService(Landroid/content/Intent;)Landroid/content/ComponentName;'
        p = self.smali(
            'a.smali',
            f'.class LA;\n\n.method a()V\n    {call}\n.end method\n\n.method b()V\n    :try_start_0\n    {call}\n'
            '    :try_end_0\n    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0\n.end method\n',
        )
        C.calls_to_other_apps(self.root)
        t = p.read_text()
        self.assertEqual((t.count('Safe;->startService('), t.count('invoke-virtual')), (1, 1))
        self.assertLess(t.index('Safe;'), t.index('b()V'))

    def test_java_and_smali_agree(self):
        """every method that the patched code calls exists in the port's Java"""
        java = {p.stem: p.read_text('utf-8') for p in (ROOT / 'tools/apk/src' / C.PORT).glob('*.java')}
        text = (ROOT / 'tools/apk/code_patches.py').read_text('utf-8')
        calls = set(re.findall(r'/(Photo|Raw|Streams|Portrait|Dng|Gallery|Hdr);->(\w+)\(', text))
        self.assertGreater(len(calls), 12)
        for cls, m in calls:
            self.assertRegex(java[cls], rf'public static [\w\[\]]+ {m}\(')
        for m in ('createSession', 'captureBurst'):  # hdr_sessions() puts the names together
            self.assertRegex(java['Hdr'], rf'public static \w+ {m}\(')
        for m in ('sdkPackageName', 'samePackage', 'identifier', 'workFolder'):
            self.assertIn(f'Port;->{m}(', text)
            self.assertRegex(java['Port'], rf'public static \w+ {m}\(')
        self.assertIn(f'NAME = "{C.NAME}"', java['Port'])


def method(name, body, args=''):
    return f'.method public {name}({args}\n    .locals 9\n{body}.end method\n'


SDK = 'com/oplus/ocs/camera/'


class Camera(Tree):
    """what the port changes in the camera's behaviour; each patch refuses code that looks different"""

    def patched(self, patch, path, text):
        p = self.smali(path, text)
        patch(self.root)
        return p.read_text()

    def test_photo(self):
        self.smali(
            SDK + 'consumer/apsAdapter/APSClient.smali',
            '.method private static fillDecisionResult(Ljava/util/HashMap;)V\n    if-eqz p0, :cond_0\n    return-void\n.end method\n',
        )
        proxy = 'Lcom/oplus/ocs/camera/metadata/parameter/CaptureRequestBuilderProxy;'
        build = f'    invoke-virtual {{v13}}, {proxy}->build()Landroid/hardware/camera2/CaptureRequest;\n'
        self.smali(
            SDK + 'producer/device/Camera2Impl$6.smali',
            'const-string v0, "onPreviewMetaArrived"\n'
            + method('onCaptureCompleted', '    return-void\n', 'La;Lb;Landroid/hardware/camera2/TotalCaptureResult;)V'),
        )
        t = self.patched(
            C.photo_plan,
            SDK + 'producer/device/Camera2Impl.smali',
            build + method('takePicture', f'{build}{build}', f'L{SDK}common/util/CameraRequestTag;La;)V') + build,
        )
        self.assertIn('.locals 9\n\n    invoke-static/range {p1 .. p1}, Ldev/opluscam/port/Photo;->begin(', t)
        self.assertEqual(t.count('invoke-static {v13}, Ldev/opluscam/port/Photo;->request('), 2)
        self.assertFalse(t.startswith('    invoke-static'))
        for name, call in ('consumer/apsAdapter/APSClient', 'plan'), ('producer/device/Camera2Impl$6', 'preview'):
            self.assertEqual((self.root / f'smali/{SDK}{name}.smali').read_text().count(f'Photo;->{call}('), 1)

    def test_raw_results(self):
        t = self.patched(
            C.raw_results,
            SDK + 'producer/device/Camera2Impl$CaptureCallback.smali',
            method('onCaptureCompleted', '    return-void\n', 'La;Lb;Landroid/hardware/camera2/TotalCaptureResult;)V'),
        )
        self.assertIn('.locals 9\n\n    invoke-static {p3}, Ldev/opluscam/port/Raw;->result(', t)

    def test_probe(self):
        """the lab's calls come after the port's own, and only with --probe"""
        result = 'La;Lb;Landroid/hardware/camera2/TotalCaptureResult;)V'
        device = f'{SDK}producer/device/Camera2Impl'
        self.smali(f'{device}$CaptureCallback.smali', method('onCaptureCompleted', '    return-void\n', result))
        C.raw_results(self.root)
        self.test_photo()
        probe.probe_calls(self.root)

        def text(name):
            return (self.root / f'smali/{name}.smali').read_text()

        t = text(device)
        self.assertEqual((t.count('Probe;->photo('), t.count('Probe;->preview(')), (2, 2))
        for part in t.split('Probe;->photo(')[:-1]:
            self.assertIn('Photo;->request(', part)
        self.assertRegex(t, r'\{v13\}, Ldev/opluscam/port/Probe;->photo\([^\n]*\n\n    invoke-virtual \{v13\}')
        for name, own, call in ((f'{SDK}consumer/apsAdapter/APSClient', 'Photo;->plan(', 'plan'), (f'{device}$6', 'Photo;->preview(', 'seen'),
                                (f'{device}$CaptureCallback', 'Raw;->result(', 'taken')):
            t = text(name)
            self.assertEqual(t.count(f'Probe;->{call}('), 1)
            self.assertLess(t.index(own), t.index('Probe;'))
        java = (ROOT / 'tools/apk/lab' / C.PORT / 'Probe.java').read_text('utf-8')
        for call in ('plan', 'preview', 'photo', 'seen', 'taken'):
            self.assertIn(f'public static void {call}(', java)
        for p in (ROOT / 'tools/apk/src').rglob('*.java'):
            self.assertNotRegex(p.read_text('utf-8'), r'Probe\.(plan|preview|photo|seen|taken)\(|ProbeFile')

    def test_one_curve_in_two_places(self):
        """Hdr.java takes back the curve that isp/develop.cpp applies"""
        there = (ROOT / 'tools/apk/isp/develop.cpp').read_text('utf-8')
        back = (ROOT / 'tools/apk/src' / C.PORT / 'Hdr.java').read_text('utf-8')

        def pairs(text, start):
            text = text[text.index(start) :]
            return re.findall(r'\{([\d.]+)f?, *([\d.]+)f?\}', text[: text.index('};')])

        curve = [(float(x), float(y)) for x, y in pairs(there, 'constexpr float CURVE')]
        levels = [(float(x), float(y)) for y, x in pairs(back, 'int[][] LEVELS')]
        self.assertGreater(len(curve), 10)
        self.assertEqual(curve, sorted(curve))
        for (x, y), (x2, y2) in zip(curve, levels, strict=True):
            self.assertEqual(x, x2)
            self.assertLessEqual(abs(y - y2), 0.5)

    def test_kernels_get_what_they_take(self):
        """the number of arguments of each GPU program, and the size of a block, in both places"""
        cpp, cl = ((ROOT / f'tools/apk/isp/develop.{x}').read_text('utf-8') for x in ('cpp', 'cl'))
        runs = re.findall(r'gpu\.run\("(\w+)"[^{]*\{([^}]*)\}', cpp)
        self.assertGreater(len(runs), 5)
        for name, args in runs:
            takes = re.search(rf'kernel void {name}\(([^)]*)\)', cl)[1]
            self.assertEqual(args.count(','), takes.count(','), name)
        self.assertEqual(re.search(r'COARSE = (\d+);', cpp)[1], re.search(r'#define COARSE (\d+)', cl)[1])

    def test_photo_streams_ask_first(self):
        for mode in 'HighPixelMode', 'LongExposureMode':
            self.smali(
                f'{SDK}producer/mode/{mode}.smali',
                '.method protected needAddToTarget(ILjava/lang/String;La;)Z\n    .locals 3\n    .param p1, "x"    # I\n'
                '        .annotation runtime Lb;\n        .end annotation\n    .end param\n\n    return v2\n.end method\n',
            )
        C.photo_streams(self.root)
        t = p = (self.root / f'smali/{SDK}producer/mode/{mode}.smali').read_text()
        self.assertLess(p.index('.end param'), t.index('Photo;->needs('))
        self.assertLess(t.index(':mode_rules\n\n'), t.index('return v2'))

    def test_features_of_the_stock_app_only(self):
        for patch, key in (
            (C.driver_flash, 'com.oplus.precapture.flash.support'),
            (C.plain_time_lapse, 'com.oplus.feature.hyper.lapse.support'),
        ):
            t = self.patched(patch, 'a.smali', f'const-string v0, "{key}"\nconst-string v1, "{key}.x"\n')
            self.assertEqual(t, f'const-string v0, "not.in.this.port"\nconst-string v1, "{key}.x"\n')
            self.assertRaises(ValueError, patch, self.root)

    def test_no_statistics(self):
        sent = method('onCommon', '    invoke-static {}, La;->send()Z\n', ')Z') + method('init', '    sput v0, La;->b:I\n', 'I)V')
        t = self.patched(
            C.no_statistics,
            'com/oplus/statistics/OplusTrack.smali',
            '.class public Lcom/oplus/statistics/OplusTrack;\n.super La;\n' + sent + method('format', '    return-object v0\n', ')La;'),
        )
        self.assertNotRegex(t, 'send|sput')
        self.assertIn('return-object v0', t)
        self.assertRegex(t, r'const/4 v0, 0x0\n\n    return v0\n\.end method')

    def test_menu_without_useless_rates(self):
        t = self.patched(
            C.slow_motion_rates,
            'com/oplus/camera/ui/menu/PreferenceMenuOptionInfo.smali',
            ':goto_9\n    iput-object v10, v9, Lyo/c;->b:Ljava/lang/String;\n    nop\n'
            '    add-int/lit8 v7, v7, 0x1\n\n    .line 3\n    goto/16 :goto_9\n',
        )
        self.assertRegex(t, r'Streams;->offered\([\s\S]*if-eqz v11, :not_offered\n    nop\n    :not_offered\n    add-int')

    def test_thumbnail_opens_any_gallery(self):
        self.smali('com/oplus/camera/MyApplication.smali', '    invoke-super {p0}, Landroid/app/Application;->onCreate()V\n')
        start = 'invoke-virtual {p0, v0}, Landroid/app/Activity;->startActivity(Landroid/content/Intent;)V\n'
        wait = '    sput-object p0, Lcom/oplus/camera/helper/LosGalleryFallback;->sPendingAct:Landroid/app/Activity;\n'
        other = self.smali('com/oplus/camera/helper/LosGalleryFallback.smali', start + wait)
        saver = self.smali(
            'a/b.smali',
            '    const-string v10, "CameraTest Picture Save End, picture.mFormat: "\n'
            '    iget-object v10, v1, Lcom/oplus/camera/picturestore/CameraPicture;->n:Ljava/lang/String;\n'
            '    iget-object v10, v1, Lcom/oplus/camera/picturestore/CameraPicture;->g:Landroid/net/Uri;\n',
        )
        t = self.patched(
            C.any_gallery,
            'com/oplus/camera/helper/GalleryHelper.smali',
            '    if-nez v1, :cond_9\n    invoke-static {v3, v2}, Lcom/oplus/camera/util/Util;->B0()Z\n    if-nez v3, :cond_0\n'
            '    if-nez v3, :cond_0\n    invoke-static {v3, v0}, Lcom/oplus/camera/helper/LosGalleryFallback;->open(La;)V\n    if-nez v3, :a\n',
        )
        self.assertNotIn('cond_0', t)
        self.assertEqual(t.count('if-nez'), 2)
        self.assertIn('{v10}, Lcom/oplus/camera/helper/LosGalleryFallback;->onFinalSaved', saver.read_text())
        self.assertIn('Gallery;->open(Landroid/app/Activity;Landroid/content/Intent;)V', other.read_text())
        self.assertIn('Gallery;->await()V', other.read_text())

    def test_embedded_gallery_is_off(self):
        t = self.patched(
            C.no_embedded_gallery,
            'a/A.smali',
            '    const-string v3, "com.oplus.camera.integration.ui.support"\n    .line 3\n    invoke-static {v3, v0, v2}, '
            'Lcom/oplus/camera/configure/CameraConfig;->d(Ljava/lang/String;ZZ)Z\n\n    .line 4\n    move-result v0\n    if-nez v0, :a\n',
        )
        self.assertIn('move-result v0\n    const/16 v0, 0x0\n    if-nez v0', t)

    def test_live_photo(self):
        read = 'Lcom/oplus/camera/configure/CameraConfig;->'
        t = self.patched(
            C.plain_live_photo,
            'a/A.smali',
            f'    const-string p1, "com.oplus.camera.livephoto.enable.eis"\n\n    invoke-static {{p1, v5, v5}}, {read}d(La;ZZ)Z\n'
            '\n    move-result p1\n    if-eqz p1, :a\n',
        )
        self.assertIn('move-result p1\n    const/16 p1, 0x0\n    if-eqz p1', t)
        size = f'    const-string p0, "com.oplus.high.livephoto.back.previewsize"\n\n    invoke-static {{p0}}, {read}x(La;)Lb;\n'
        t = self.patched(C.live_photo_preview, 'a/A.smali', size * 2)
        self.assertEqual(t.count('{p0}, Ldev/opluscam/port/Streams;->livePhotoPreview('), 2)

    def test_tap_ends_a_live_photo(self):
        timer = self.smali(
            'vh/b.smali',
            '    const-string v6, "readData, first readData call."\n    iput v2, v1, Lvh/b;->q:I\n\n    const-wide/16 v8, 0x1f4\n\n'
            '    invoke-interface {v7, v8, v9, v6}, Ls9/c;->i0(JLjava/lang/Runnable;)V\n.end method\n',
        )
        t = self.patched(
            C.live_photo_ends_at_the_tap,
            'a/a.smali',
            '    iget v3, v3, Lvh/a2;->R:I\n    if-eq v3, v6, :a\n    iget v3, v0, Lvh/b;->q:I\n\n    if-lt v3, v5, :b\n    goto :c\n'
            '    const-string v8, "onIdleTimeout, try stop capture, mIdleTimeoutRetryCount:"\n    iget v8, v0, Lvh/b;->q:I\n',
        )
        self.assertRegex(t, r'waits\(I\)I\n\n    move-result v3\n\n    iput v3, v0, Lvh/b;->q:I\n\n    if-lt v3')
        self.assertIn('{v6}, Ldev/opluscam/port/Gallery;->clip(Ljava/lang/Runnable;)V', timer.read_text())

    def test_work_files_stay_with_the_app(self):
        get = (
            '    sget-object v3, Landroid/os/Environment;->DIRECTORY_{};\n\n    .line 2\n'
            '    invoke-static {{v3}}, Landroid/os/Environment;->getExternalStoragePublicDirectory(La;)Lb;\n'
        )
        pictures = get.format('PICTURES:Ljava/lang/String')
        t = self.patched(C.work_files, 'a/A.smali', pictures * 3 + get.format('DCIM:Ljava/lang/String'))
        self.assertEqual(t.count('Ldev/opluscam/port/Port;->workFolder('), 3)
        self.assertEqual(t.count('getExternalStoragePublicDirectory'), 1)

    def test_hdr_frames(self):
        session = 'Landroid/hardware/camera2/CameraCaptureSession'
        burst = (
            f'    invoke-virtual {{v0, v2, v5, v10}}, {session};->captureBurst(Ljava/util/List;'
            f'{session}$CaptureCallback;Landroid/os/Handler;)I\n'
        )
        create = (
            '    invoke-virtual {v1, v2}, Landroid/hardware/camera2/CameraDevice;->createCaptureSession('
            'Landroid/hardware/camera2/params/SessionConfiguration;)V\n'
        )
        t = self.patched(C.hdr_sessions, f'{SDK}producer/device/Camera2Impl.smali', create + burst * 4)
        self.assertIn('{v1, v2}, Ldev/opluscam/port/Hdr;->createSession(Landroid/hardware/camera2/CameraDevice;', t)
        self.assertEqual(t.count(f'{{v0, v2, v5, v10}}, Ldev/opluscam/port/Hdr;->captureBurst({session};Ljava/util/List;'), 4)

    def test_readers_of_a_size_that_the_driver_has(self):
        pool = f'L{SDK}common/surface/SurfacePool;'
        t = self.patched(
            C.full_size_streams,
            f'{SDK}producer/decision/SurfaceDecision.smali',
            f'    invoke-static {{}}, {pool}->getInstance(){pool}\n\n    move-result-object v1\n\n    .line 9\n'
            f'    invoke-virtual {{v1, v0}}, {pool}->createImageReader(La;)Lb;\n',
        )
        self.assertLess(t.index('{v0}, Ldev/opluscam/port/Streams;->fit('), t.index('getInstance'))

    def test_streams_in_the_configuration(self):
        def kinds(case, *streams):
            return [tuple(s.items())[0] for s in B.image_streams(case, [dict([s]) for s in streams])]

        lenses = B.GROUPS['rear_sat']
        self.assertEqual(
            kinds('sat_photo_case', ('preview', 'rear_sat'), ('preview_in_preview', 'rear_sat'), ('raw_output', 'rear_sat'),
                  ('capture_raw10_dol', 'rear_sat'), ('capture_meta', 'rear_sat')),
            [('preview', 'rear_sat'), *(('raw_output', lens) for lens in lenses)],
        )
        self.assertEqual(
            kinds('portrait_x', ('raw_output', 'rear_main'), ('raw_output', 'rear_wide')), [('raw_output', 'rear_main')])
        # where the driver develops the photos
        self.assertEqual(
            kinds('professional_case', ('preview', 'rear_sat'), ('raw_output', 'rear_sat')),
            [('preview', 'rear_sat'), *(('capture_yuv', lens) for lens in lenses)],
        )
        self.assertEqual(
            kinds('ai_high_pixel_case', ('raw16_output', 'rear_main'), ('capture', 'rear_main')), [('capture', 'rear_main')])
        self.assertIn(('raw16_output', 'rear_tele'), kinds('professional_case', ('raw16_output', 'rear_sat')))

    def test_two_exposures_only_for_the_probe(self):
        streams = [{'preview': 'rear_sat'}, {'capture_raw10_dol': 'rear_sat'}, {'capture_meta': 'rear_sat'}]
        self.assertEqual(B.image_streams('sat_photo_case', streams), streams[:1])
        self.assertEqual(B.image_streams('sat_photo_case', streams, True), streams[:2])
        for case in ('portrait_x', 'professional_case'):
            self.assertEqual(B.image_streams(case, streams, True), streams[:1])

    def test_masters_look(self):
        d = b'LMT = 1\nODT = 1\nSAT = 1\nLMT = 1\nODT = 1\n'
        self.assertEqual(B.master_tones(d), b'LMT = 0\nODT = 0\nSAT = 1\nLMT = 0\nODT = 0\n')
        self.assertRaises(ValueError, B.master_tones, b'LMT = 1\n')


class Native(unittest.TestCase):
    def test_folder_of_compiled_programs(self):
        d = N.convert(elf64(b'\0/data/vendor/camera/\0'))
        self.assertIn(b'\0/proc/self/fd/0/var/\0', d)

    def test_half_a_path_in_an_instruction(self):
        text, code = b'\0' * 7 + b'\0/odm/lib64\0', bytearray()
        # adrp x8, 0; add x8, x8, #text; movz w9, #"64"
        at = 0x40 + 56
        code += struct.pack('<III', 0x90000008, 0x91000108 | (at + 8) << 10, 0x528686C9)
        d = bytearray(b'\x7fELF\x02' + bytes(0x3B))
        struct.pack_into('<Q', d, 0x20, 0x40)
        struct.pack_into('<H', d, 0x38, 1)
        struct.pack_into('<H', d, 0x36, 56)
        body = text + bytes(-(at + len(text)) % 4) + code
        d += struct.pack('<IIQQQQQQ', 1, 5, 0, 0, 0, at + len(body), at + len(body), 0) + body
        out, n = N.split_folder(bytes(d))
        self.assertEqual(n, 1)
        word = struct.unpack('<I', out[-4:])[0]
        self.assertEqual((word >> 5 & 0xFFFF).to_bytes(2, 'little'), N.LIB64[1][8:])
        self.assertEqual(word & 31, 9)
        self.assertEqual(len(out), len(d))

    def test_one_lens_portrait(self):
        test, branch, three = b'\xbf\x06\x00\x71', b'\x01\x02\x00\x54', b'\x60\x00\x80\x52'
        self.assertEqual(N.one_lens_portrait(b'ab' + test + branch + three), b'ab' + test + b'\x1f\x20\x03\xd5' + three)
        self.assertRaises(ValueError, N.one_lens_portrait, test + branch)

    def test_optional_tone_curve(self):
        entry = b'\x81\xdf\x98\x52\xe4\x03\x1f\x2a\0\0\0\x94'
        d = N.optional_tone_curve((entry + b'\xa0\0\0\x34') * 2)  # cbz w0, +5
        self.assertEqual(d, (entry + b'\x05\0\0\x14') * 2)  # b +5
        self.assertRaises(ValueError, N.optional_tone_curve, entry + b'\xa0\0\0\x34')

    def test_library_that_stands_for_another(self):
        self.assertEqual(N.needs(b'x\0libold-long.so\0y', 'libold-long.so', 'libnew.so'), b'x\0libnew.so\0\0\0\0\0\0y')
        self.assertRaises(ValueError, N.needs, b'\0libother.so\0', 'libold.so', 'libnew.so')

    def test_function_from_another_library(self):
        names = b'\0_Zmine\0_Zother\0'
        symbols = bytes(24) + b''.join(struct.pack('<IBBHQQ', at, 0x12, 0, 7, 0x1000 + at, 8) for at in (1, 8))
        d = bytearray(b'\x7fELF\x02\x01' + bytes(0x3A) + names + symbols)
        struct.pack_into('<Q', d, 0x28, len(d))
        struct.pack_into('<HHH', d, 0x3A, 64, 3, 0)
        d += bytes(64)
        d += struct.pack('<IIQQQQIIQQ', 0, 3, 0, 0, 64, len(names), 0, 0, 1, 0)
        d += struct.pack('<IIQQQQIIQQ', 0, 11, 0, 0, 64 + len(names), len(symbols), 1, 1, 8, 24)
        out = N.imported(bytes(d), '_Zother')
        first, second = (struct.unpack_from('<IBBHQQ', out, 64 + len(names) + 24 * i) for i in (1, 2))
        self.assertEqual(first[3:], (7, 0x1001, 8))
        self.assertEqual(second[3:], (0, 0, 0))
        self.assertRaises(ValueError, N.imported, bytes(d), '_Zmissing')
        # and a function under another name
        other = N.renamed_imports(out, {'_Zmine': '_Zours', '_Zother': '_Zotter'})
        self.assertIn(b'\0_Zmine\0', other, 'its own function keeps its name')
        self.assertNotIn(b'_Zother', other)

    def test_isp_has_the_functions_that_the_engine_gets(self):
        code = ''.join(p.read_text('utf-8') for p in (ROOT / 'tools/apk/isp').glob('*.cpp'))
        for f in (*N.LOCKS.values(), 'camApsBufferGetPixelFormat'):
            self.assertRegex(code, rf'visibility\("default"\)\)\) int {f}\(')

    def test_changed_libraries_are_refused(self):
        self.assertRaises(ValueError, N.colour_long_exposure, bytes(64))

    def test_libraries_only_for_unused_ones(self):
        libs = {
            'libA.so': b'\0libB.so\0libShared.so\0libRaw.so\0',
            'libB.so': b'',
            'libRaw.so': b'\0libRaw.so\0libRawHelp.so\0libShared.so\0',
            'libRawHelp.so': b'\0libRawModel.so\0',
            'libRawModel.so': b'\0libRawHelp.so\0',
            'libShared.so': b'',
            'libJava.so': b'',
        }
        self.assertEqual(sorted(N.without(libs, {'libRaw.so'})), ['libA.so', 'libB.so', 'libJava.so', 'libShared.so'])


def elf64(body):
    """a 64-bit file with one empty section"""
    d = bytearray(b'\x7fELF\x02\x01' + bytes(0x3A) + body)
    struct.pack_into('<Q', d, 0x28, len(d))
    struct.pack_into('<HHH', d, 0x3A, 64, 1, 0)
    return bytes(d) + bytes(64)


class Guard(Tree):
    class Api:
        def errors(self, cls, name, args):
            return {'hidden': (G.REFUSED, G.MISSING), 'asks': (G.REFUSED,)}.get(name, ())

    def guard(self, body):
        p = self.smali('a.smali', f'.class LA;\n\n.method a()V\n{body}\n    return-void\n.end method\n')
        try:
            G.guard(self.root, self.Api(), {'ours/B'})
        except ValueError:  # nothing to guard
            pass
        return p.read_text()

    def test_result_becomes_zero_and_the_method_goes_on(self):
        t = self.guard('    invoke-static {}, Landroid/x/Y;->hidden()J\n\n    .line 1\n    .line 2\n    move-result-wide v3\n')
        self.assertEqual(t.count('.catch'), 2)
        self.assertRegex(t, r':port_end_1\n(    \.catch .*\n){2}\n    move-result-wide v3\n\n    :port_after_1\n')
        self.assertRegex(t, r':port_handler_1\n.*refused\(\)V\n\n    const-wide/16 v3, 0x0\n\n    goto/32 :port_after_1\n')

    def test_only_what_nothing_catches(self):
        t = self.guard(
            '    :try_start_0\n    invoke-static {}, Landroid/x/Y;->asks()V\n\n    invoke-static {}, Landroid/x/Y;->hidden()V\n'
            '    :try_end_0\n    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0\n'
        )
        self.assertEqual(t.count(':port_handler_1'), 2)
        self.assertNotIn(G.REFUSED, t)
        self.assertLess(t.index(G.MISSING), t.index('Ljava/lang/Exception;'))

    def test_result_behind_the_end_of_a_try_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'another place'):
            self.smali(
                'b.smali',
                '.class LB;\n\n.method b()V\n    :try_start_0\n    invoke-static {}, Landroid/x/Y;->hidden()I\n    :try_end_0\n'
                '    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0\n\n    move-result v0\n.end method\n',
            )
            G.guard(self.root, self.Api(), set())

    def test_missing_class_as_well_as_missing_method(self):
        call = '    invoke-static {}, Landroid/x/Y;->hidden()V\n'
        one = f'    :try_start_0\n{call}    :try_end_0\n    .catch Ljava/lang/NoSuchMethodError; {{:try_start_0 .. :try_end_0}} :catch_0\n'
        both = one.replace('_0', '_1') + '    .catch Ljava/lang/NoClassDefFoundError; {:try_start_1 .. :try_end_1} :catch_2\n'
        # the camera's catch for one of them alone doesn't count
        self.assertIn(G.MISSING, self.guard(one))
        self.assertNotIn(G.MISSING, self.guard(both))
        p = self.smali('a.smali', f'.class LA;\n\n.method a()V\n{one}{both}.end method\n')
        G.widen(self.root)
        t = p.read_text()
        self.assertIn(f'.catch {G.MISSING} {{:try_start_0 .. :try_end_0}} :catch_0', t)
        self.assertEqual((t.count(G.MISSING), t.count('NoSuchMethodError')), (1, 1))

    def test_own_and_public_calls_stay(self):
        body = '    invoke-static {}, Lours/B;->hidden()V\n\n    invoke-static {}, Landroid/x/Y;->plain()V\n'
        self.assertNotIn('port_', self.guard(body))


class Packing(Tree):
    def test_equal_files_once_and_names_android_unpacks(self):
        a, b = self.root / 'a.bin', self.root / 'b.bin'
        a.write_bytes(b'same')
        b.write_bytes(b'same')
        files, links = B.package(
            {'lib_x_1.0.so': b'code'},
            {'lib_x_1.0.so': 'com.x@1.0.so'},
            [('odm/etc/camera/a', a), ('odm/etc/camera/b', b)],
        )
        self.assertEqual(len(files), 2)
        got = dict(reversed(line.split('\t')) for line in links.decode().splitlines())
        self.assertEqual(got['odm/lib64/com.x@1.0.so'], 'lib_x_1.0.so')
        self.assertEqual(got['odm/etc/camera/a'], got['odm/etc/camera/b'])
        with self.assertRaises(ValueError):
            B.package({'lib@.so': b''}, {}, [])

    def test_library_renames_reach_their_users(self):
        libs = {'com.a@1.so': b'\0com.a@1.so\0', 'libb.so': b'\0com.a@1.so\0xcom.a@1.so\0'}
        out, names = N.lib_names(libs)
        self.assertEqual(names, {'lib.a_1.so': 'com.a@1.so'})
        self.assertEqual(out, {'lib.a_1.so': b'\0lib.a_1.so\0', 'libb.so': b'\0lib.a_1.so\0xcom.a@1.so\0'})

    def test_entries_written_past_zipfile_are_readable(self):
        p = self.root / 'x.zip'
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('first', b'1')
            B.add_entries(z, [('a', b'a' * 5000), ('b', bytes(range(256)))])
            z.writestr('last', b'2')
        with zipfile.ZipFile(p) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual([len(z.read(n)) for n in z.namelist()], [1, 5000, 256, 1])


if __name__ == '__main__':
    unittest.main()

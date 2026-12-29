"""Changes to the camera app's and SDK's code and manifest that make them an ordinary app.

They run after the module's own patches (tools/patches.py) on the folders that apktool unpacked.
"""

import concurrent.futures as cf
import re
from pathlib import Path

import native as N

STOCK = 'com.oplus.camera'
# as long as the stock name, so that paths inside the native libraries can be changed in place
NAME = 'dev.opluscam.app'
LABEL = 'OplusCam'
MIN_SDK = 36
PORT = 'dev/opluscam/port'
# the folders that Port.prepare() opens; they are right for every user of the phone
DATA_DIR, LIB_DIR, DSP_DIR = '/proc/self/fd/0', '/proc/self/fd/1', '/proc/self/fd/2'


def edit_smali(root, needle, edit, only=lambda p: True):
    """run edit(text, path) -> (text, changes) over every class containing `needle`; total changes"""

    def one(p):
        t = p.read_bytes()
        if needle not in t or not only(p):
            return 0
        t, k = edit(t.decode('utf-8'), p)
        if k:
            p.write_text(t, encoding='utf-8', newline='\n')
        return k

    with cf.ThreadPoolExecutor(16) as ex:
        return sum(ex.map(one, Path(root).glob('smali*/**/*.smali'), chunksize=256))


def need(n, what):
    if not n:
        raise ValueError(f'not found: {what}')
    return n


# ---------------------------------------------------------------- the app's own name


def in_sdk(p):
    """OnePlus's camera SDK, also the parts of it inside the app"""
    return '/com/oplus/ocs/' in p.as_posix()


def provider_names(manifest):
    """every provider and permission that the manifest declares: old name -> new name"""
    old = set()
    # those in <queries> belong to other apps
    declared = re.sub(r'<queries>.*?</queries>', '', manifest, flags=re.S)
    for a in re.findall(r'<provider [^>]*android:authorities="([^"]*)"', declared):
        old.update(a.split(';'))
    old.update(re.findall(r'<permission [^>]*android:name="([^"]*)"', manifest))
    return {o: NAME + o[len(STOCK) :] if o.startswith(STOCK + '.') else f'{NAME}.{o}' for o in old}


OWN_PATH = re.compile(r'((?:/data/data|/data/user/0|Android/data)/)' + re.escape(STOCK) + r'(?=["/])')


def own_paths(root):
    """the app's own folders in the SDK"""
    n = edit_smali(root, STOCK.encode(), lambda t, p: OWN_PATH.subn(lambda m: m[1] + NAME, t))
    return f'{need(n, "own folders")} paths'


def own_name(root):
    """The app is com.oplus.camera only toward the SDK and the camera service. Android knows it as
    NAME, so that it can be installed next to the stock camera."""
    names = provider_names((Path(root) / 'AndroidManifest.xml').read_text(encoding='utf-8'))
    exact = re.compile(
        r'(const-string(?:/jumbo)? \w+, "(?:content://)?)('
        + '|'.join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        + r')(?=["/?])'
    )
    whole = re.compile(r'(const-string(?:/jumbo)? \w+, )"' + re.escape(STOCK) + '"')

    def edit(t, p):
        t, a = exact.subn(lambda m: m[1] + names[m[2]], t)
        t, c = OWN_PATH.subn(lambda m: m[1] + NAME, t)
        t, b = (t, 0) if in_sdk(p) else whole.subn(lambda m: f'{m[1]}"{NAME}"', t)
        return t, a + b + c

    n = need(edit_smali(root, b'const-string', edit), 'package names')
    return f'{n} names'


SAME = re.compile(
    r'(const-string(?:/jumbo)? (\w+), "(?:' + re.escape(STOCK) + '|' + re.escape(NAME) + r')"\n'
    r'(?:(?!\n\.end method|const-string)[\s\S]){0,700}?)'
    r'invoke-virtual (\{(?:\2, \w+|\w+, \2)\}), Ljava/lang/String;->equals\(Ljava/lang/Object;\)Z'
)
GET_NAME = re.compile(
    r'invoke-virtual(/range)? (\{[^}]*\}), Landroid/content/Context;->getPackageName\(\)Ljava/lang/String;'
)


def sdk_name(root):
    """getPackageName() inside the SDK -> the stock name; comparisons with it accept both names"""
    a = edit_smali(
        root,
        b'getPackageName()',
        lambda t, p: GET_NAME.subn(
            rf'invoke-static\1 \2, L{PORT}/Port;->sdkPackageName(Landroid/content/Context;)Ljava/lang/String;', t
        ),
        only=in_sdk,
    )
    b = edit_smali(
        root,
        b'"',
        lambda t, p: SAME.subn(
            rf'\1invoke-static \3, L{PORT}/Port;->samePackage(Ljava/lang/String;Ljava/lang/Object;)Z', t
        )
        if STOCK in t or NAME in t
        else (t, 0),
    )
    return f'{need(a, "getPackageName in the SDK")} reads, {need(b, "comparisons")} comparisons'


IDENTIFIER = re.compile(
    r'invoke-virtual(/range)? (\{[^}]*\}), Landroid/content/res/Resources;->getIdentifier'
    r'\(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;\)I'
)


def resource_names(root):
    """resources keep the stock package name; code asks for them by getPackageName()"""
    to = (
        rf'invoke-static\1 \2, L{PORT}/Port;->identifier(Landroid/content/res/Resources;'
        r'Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)I'
    )
    n = edit_smali(root, b'->getIdentifier(', lambda t, p: IDENTIFIER.subn(to, t))
    return f'{need(n, "getIdentifier")} lookups'


# ---------------------------------------------------------------- files

# folders of the ROM -> the app's own (longest first)
MOVED = (
    ('/odm/lib/rfsa/adsp', DSP_DIR),
    ('/system_ext/lib64', LIB_DIR),
    ('/odm/lib64', LIB_DIR),
    ('/odm/etc/camera', DATA_DIR),
    ('/odm', DATA_DIR + '/../..'),
)


def data_paths(root):
    """the ROM's folders in the Java code -> the app's own copy (native code: native.py)"""
    pat = re.compile(r'(const-string(?:/jumbo)? \w+, ")(/(?:odm|system_ext/lib64)(?=["/])[^"\n]*)(?=")')

    def path(m):
        parts = m[2].split(';')
        for old, new in MOVED:
            parts = [new + x[len(old) :] if x == old or x.startswith(old + '/') else x for x in parts]
        return m[1] + ';'.join(parts)

    n = sum(edit_smali(root, k, lambda t, p: pat.subn(path, t)) for k in (b'"/odm', b'"/system_ext/lib64'))
    return f'{need(n, "/odm paths")} paths'


def vendor_data(root):
    """The camera keeps imported looks (LUT), presets and watermarks in /data/vendor, which is closed to
    ordinary apps. Port.prepare() makes folders for them; the native code finds those by the same names."""
    old, new = (x.decode() for x in (N.VENDOR_DATA, N.FOLDERS[N.VENDOR_DATA]))
    pat = re.compile(rf'((?:const-string(?:/jumbo)? \w+,|\.field [^\n"]*=) "){old}(?=[_/"])')
    n = edit_smali(root, old.encode(), lambda t, p: pat.subn(rf'\g<1>{new}', t))
    return f'{need(n, "/data/vendor/camera")} paths'


# ---------------------------------------------------------------- things only a system app can do

REFUSED = re.compile(
    r'(invoke-static(?:/range)? \{[^}]*\}), Landroid/provider/Settings\$(System|Secure|Global);->'
    r'(putInt|putString)(?:ForUser)?(\(Landroid/content/ContentResolver;Ljava/lang/String;(?:I|Ljava/lang/String;)I?\)Z)'
)


def refused_calls(root):
    """framework calls that throw in an ordinary app -> Safe.java"""
    n = edit_smali(
        root, b'Settings$', lambda t, p: REFUSED.subn(rf'\1, L{PORT}/Safe;->\3\2\4', t)
    )
    need(n, 'settings writes')
    props = re.compile(rf'(invoke-static \{{[^}}]*\}}), L[\w/]+/os/SystemProperties;->set(\({_S}{_S}\)V)')
    k = edit_smali(
        root, b'/SystemProperties;->set(', lambda t, p: props.subn(rf'\1, L{PORT}/Safe;->setProperty\2', t)
    )
    return f'{n} settings writes, {need(k, "system properties")} system properties'


# Safe.java has a method of the same name, with the object as an extra first argument
_CONTEXT, _RESOLVER, _INTENT, _URI = (
    f'Landroid/{x};' for x in ('content/Context', 'content/ContentResolver', 'content/Intent', 'net/Uri')
)
_S = 'Ljava/lang/String;'
_FILTER = 'Landroid/content/BroadcastReceiver;Landroid/content/IntentFilter;'
OTHER_APPS = {
    f'{owner}->{call}'
    for owner, calls in {
        _CONTEXT: (
            f'bindService({_INTENT}Landroid/content/ServiceConnection;I)Z',
            f'bindService({_INTENT}ILjava/util/concurrent/Executor;Landroid/content/ServiceConnection;)Z',
            f'startService({_INTENT})Landroid/content/ComponentName;',
            f'startForegroundService({_INTENT})Landroid/content/ComponentName;',
            f'stopService({_INTENT})Z',
            f'startActivity({_INTENT})V',
            f'startActivity({_INTENT}Landroid/os/Bundle;)V',
            f'sendBroadcast({_INTENT})V',
            f'sendBroadcast({_INTENT}{_S})V',
            f'registerReceiver({_FILTER}){_INTENT}',
            f'registerReceiver({_FILTER}I){_INTENT}',
            f'registerReceiver({_FILTER}{_S}Landroid/os/Handler;){_INTENT}',
            f'registerReceiver({_FILTER}{_S}Landroid/os/Handler;I){_INTENT}',
        ),
        'Landroid/app/Activity;': (
            f'startActivity({_INTENT})V',
            f'startActivity({_INTENT}Landroid/os/Bundle;)V',
            f'startActivityForResult({_INTENT}I)V',
        ),
        _RESOLVER: (
            f'registerContentObserver({_URI}ZLandroid/database/ContentObserver;)V',
            f'registerContentObserver({_URI}ZLandroid/database/ContentObserver;I)V',
            f'acquireContentProviderClient({_URI})Landroid/content/ContentProviderClient;',
            f'acquireUnstableContentProviderClient({_URI})Landroid/content/ContentProviderClient;',
            f'acquireUnstableContentProviderClient({_S})Landroid/content/ContentProviderClient;',
            f'call({_URI}{_S}{_S}Landroid/os/Bundle;)Landroid/os/Bundle;',
            f'call({_S}{_S}{_S}Landroid/os/Bundle;)Landroid/os/Bundle;',
            f'query({_URI}[{_S}{_S}[{_S}{_S})Landroid/database/Cursor;',
            f'query({_URI}[{_S}Landroid/os/Bundle;Landroid/os/CancellationSignal;)Landroid/database/Cursor;',
            f'insert({_URI}Landroid/content/ContentValues;){_URI}',
            f'update({_URI}Landroid/content/ContentValues;{_S}[{_S})I',
            f'delete({_URI}{_S}[{_S})I',
        ),
    }.items()
    for call in calls
}
CALL = re.compile(r'invoke-virtual(/range)? (\{[^}]*\}), ((L[^;\n]+;)->([^\n]+))')
HANDLED = {
    f'Ljava/lang/{x};' for x in ('SecurityException', 'RuntimeException', 'Exception', 'Throwable')
} | {'Landroid/content/ActivityNotFoundException;'}
TRY = re.compile(r'\.catch (L[^;]+;) \{(:\w+) \.\. (:\w+)\}')


def calls_to_other_apps(root):
    """calls that throw when Android refuses them, and that nothing catches -> Safe.java"""

    def method(m):
        changed = [0]
        t = m[0]
        spans = [
            (t.index(f'\n    {a}\n'), t.index(f'\n    {b}\n')) for c, a, b in TRY.findall(t) if c in HANDLED
        ]

        def one(k):
            if k[3] not in OTHER_APPS or any(a < k.start() < b for a, b in spans):
                return k[0]
            changed[0] += 1
            name, args = k[5].split('(', 1)
            # Activity's own methods are the Context's, except the one that returns a result
            owner = k[4] if name == 'startActivityForResult' or k[4] == _RESOLVER else _CONTEXT
            return f'invoke-static{k[1] or ""} {k[2]}, L{PORT}/Safe;->{name}({owner}{args}'

        return CALL.sub(one, t), changed[0]

    def edit(t, p):
        n = 0

        def sub(m):
            nonlocal n
            new, k = method(m)
            n += k
            return new

        return re.sub(r'\n\.method [\s\S]*?\n\.end method', sub, t), n

    return f'{need(edit_smali(root, b"Landroid/", edit), "calls to other apps")} calls'


# framework extensions whose libraries need Android's own internals (native.PLATFORM_ONLY)
NO_LIBRARY = (
    'android/view/SurfaceExtImpl',
    'com/oplus/media/OplusHeifConverter',
    'com/oplus/media/OplusHeifWriter',
    'com/oplus/media/OplusImageHdrImpl',
    'android/hardware/camera2/OplusCameraManager',
)


def natives_without_library(root):
    """native methods that can't exist in an app -> do nothing and return 0, false or null"""

    def body(m):
        head, ret = m[1].replace(' native ', ' '), m[2]
        if ret == 'V':
            code = '    .locals 0\n\n    return-void\n'
        elif ret in 'JD':
            code = '    .locals 2\n\n    const-wide/16 v0, 0x0\n\n    return-wide v0\n'
        else:
            code = f'    .locals 1\n\n    const/4 v0, 0x0\n\n    return{"-object" if ret[0] in "L[" else ""} v0\n'
        return f'{head}{ret}\n{code}.end method'

    done = 0
    for c in NO_LIBRARY:
        p = Path(root) / f'smali/{c}.smali'
        t = p.read_text(encoding='utf-8')
        t, n = re.subn(r'(\.method [^\n]* native [^\n]*\))(\S+)\n\.end method', body, t)
        t, k = re.subn(
            r'\n    invoke-static \{v\d+\}, Ljava/lang/System;->loadLibrary\(Ljava/lang/String;\)V\n', '\n', t
        )
        if not n or k != 1 or re.search(r'\n\.method [^\n]* native ', t):
            raise ValueError(f'{c}: {n} native methods, {k} loadLibrary')
        p.write_text(t, encoding='utf-8', newline='\n')
        done += n
    return f'{done} methods'


# ---------------------------------------------------------------- the engine


def driver_operation(root):
    """the number of the driver's operation goes through Streams.java when a session starts"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/device/Camera2Impl.smali'
    t = p.read_text(encoding='utf-8')
    t, n = re.subn(
        r'(new-instance v\d+, Landroid/hardware/camera2/params/SessionConfiguration;\s+invoke-virtual/range \{p1 \.\. p1\}, '
        r'[^\n]*->getOperationMode\(\)I\s+move-result (v\d+)\n)',
        rf'\1\n    invoke-static {{\2}}, L{PORT}/Streams;->operation(I)I\n\n    move-result \2\n',
        t,
    )
    if n != 1:
        raise ValueError(f'{n} places that start a session')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'Camera2Impl'


def one_lens_portrait(root):
    """the engine's table of steps per camera mode goes through Portrait.java, and the streams of the
    second lens, which the driver can swap in for close subjects, are not asked for"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/consumer/apsAdapter/config/AlgoSwitchConfig.smali'
    t = p.read_text(encoding='utf-8')
    head, name, rest = t.partition('parseConfigData(Ljava/lang/String;)V\n')
    rest, n = re.subn(
        r'(invoke-direct \{(v\d+), p0\}, Lorg/json/JSONObject;-><init>\(Ljava/lang/String;\)V\n)',
        rf'\1\n    invoke-static {{\2}}, L{PORT}/Portrait;->useOneLens(Lorg/json/JSONObject;)V\n',
        rest,
        count=1,
    )
    if n != 1:
        raise ValueError('the reader of the table of steps looks different')
    p.write_text(head + name + rest, encoding='utf-8', newline='\n')

    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/mode/PortraitMode.smali'
    t = p.read_text(encoding='utf-8')
    t, n = re.subn(
        r'(\.method public isSupportPortraitFallBack\(Ljava/lang/String;\)Z\n).*?(\.end method)',
        r'\1    .locals 0\n\n    const/4 p0, 0x0\n\n    return p0\n\2',
        t,
        flags=re.S,
    )
    if n != 1:
        raise ValueError(f'{n} times isSupportPortraitFallBack')
    call = f'invoke-static {{p2}}, L{PORT}/Portrait;->request(Lcom/oplus/ocs/camera/common/util/CameraRequestTag;)V\n'
    t, n = re.subn(
        r'(\n\.method public createRequestTag\()(.*?)(?=\n\.end method)',
        lambda x: x[1] + re.sub(r'\n    (return-object p2)', rf'\n    {call}\n    \1', x[2]),
        t,
        flags=re.S,
    )
    t, m = re.subn(r'(    invoke-super \{p0, p1, p2, p3\}, [^\n]*;->updateCaptureRequestTag\([^\n]*\n)', rf'\1\n    {call}', t)
    if (n, m, t.count(call)) != (1, 1, 2):
        raise ValueError(f'{n} and {m} places with the settings of a frame')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'AlgoSwitchConfig, PortraitMode'


def stream_formats(root):
    """the format of each stream comes from Streams.format()"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/mode/BaseMode.smali'
    mode = 'Lcom/oplus/ocs/camera/producer/mode/BaseMode;'
    texts = 'Ljava/lang/String;' * 3
    t, n = re.subn(
        rf'invoke-virtual (\{{[^}}]+\}}), {mode}->getSurfaceFormatBySurfaceType\({texts}\)I',
        rf'invoke-static \1, L{PORT}/Streams;->format({mode}{texts})I',
        p.read_text(encoding='utf-8'),
    )
    if n != 3:
        raise ValueError(f'{n} places that ask for the format of a stream')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'BaseMode'


def ten_bit_readers(root):
    """the images of a 10-bit stream come through Streams.reader()"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/common/surface/SurfacePool.smali'
    t, n = re.subn(
        r'invoke-virtual \{(v\d+)\}, Landroid/media/ImageReader\$Builder;->build\(\)Landroid/media/ImageReader;',
        lambda m: f'invoke-static {{{m[1]}, p1}}, L{PORT}/Streams;->reader(Landroid/media/ImageReader$Builder;'
        'Lcom/oplus/ocs/camera/common/surface/SurfaceWrapper;)Landroid/media/ImageReader;',
        p.read_text(encoding='utf-8'),
    )
    if n != 1:
        raise ValueError(f'{n} readers with a colour space')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'SurfacePool'


def high_speed_readers(root):
    """Streams.java hears of each session, and makes the readers of its ordinary streams"""
    sdk = Path(root) / 'smali/com/oplus/ocs/camera'
    for path, pattern, new in (
        (
            'producer/ProducerImpl',
            r'(const-string v\d+, "configureSession, operationMode: "\n.{0,400}?'
            r'invoke-virtual \{p1, (p\d+)\}, Ljava/lang/StringBuilder;->append\(I\)Ljava/lang/StringBuilder;\n)',
            rf'\1\n    invoke-static {{\2}}, L{PORT}/Streams;->session(I)V\n',
        ),
        (
            'common/surface/SurfacePool',
            r'Landroid/media/ImageReader;->newInstance\(IIIIJ\)',
            f'L{PORT}/Streams;->reader(IIIIJ)',
        ),
    ):
        p = sdk / f'{path}.smali'
        t, n = re.subn(pattern, new, p.read_text(encoding='utf-8'), flags=re.S)
        if n != 1:
            raise ValueError(f'{path}: {n} places for the readers of a session')
        p.write_text(t, encoding='utf-8', newline='\n')
    return 'ProducerImpl, SurfacePool'


def helper_streams(root):
    """The small images for the zoom's overview and for scene detection come in the smallest size there
    is. In OnePlus's video operations the driver takes one that is 480 or 512 wide for a stream of its
    own, and crashes; from 640 on it does not."""
    p = Path(root) / 'smali/com/oplus/ocs/camera/common/util/Util.smali'
    t = p.read_text(encoding='utf-8')
    head, name, rest = t.partition('.method public static getMinSizeByRatio(')
    rest, n = re.subn(
        r'(getWidth\(\)I\s+(?:\.line \d+\s+)?move-result (v\d+)\n)(.*?if-lez v\d+, :\w+\s+(?:\.line \d+\s+)?goto (:\w+))',
        r'\1\n    const/16 v5, 0x280\n\n    if-lt \2, v5, \4\n\3',
        rest,
        count=1,
        flags=re.S,
    )
    if n != 1:
        raise ValueError('getMinSizeByRatio looks different')
    p.write_text(head + name + rest, encoding='utf-8', newline='\n')
    return 'Util'


def photo_plan(root):
    """the engine's plan for a photo and the photo's requests go through Photo.java"""
    sdk = Path(root) / 'smali/com/oplus/ocs/camera'
    p = sdk / 'consumer/apsAdapter/APSClient.smali'
    t = p.read_text(encoding='utf-8')
    t, n = re.subn(
        r'(\.method private static fillDecisionResult\(Ljava/util/HashMap;.*?if-eqz p0, :\w+\n)',
        rf'\1\n    invoke-static {{p0}}, L{PORT}/Photo;->plan(Ljava/util/Map;)V\n',
        t,
        count=1,
        flags=re.S,
    )
    if n != 1:
        raise ValueError('fillDecisionResult not found')
    p.write_text(t, encoding='utf-8', newline='\n')

    device = sdk / 'producer/device'
    p = device / 'Camera2Impl.smali'
    t = p.read_text(encoding='utf-8')
    start = t.index('.method public takePicture(')
    end = t.index('.end method', start)
    proxy = 'Lcom/oplus/ocs/camera/metadata/parameter/CaptureRequestBuilderProxy;'
    body, n = re.subn(
        rf'(    invoke-virtual \{{(v\d+)\}}, {proxy}->build\()',
        rf'    invoke-static {{\2}}, L{PORT}/Photo;->request({proxy})V\n\n\1',
        t[start:end],
    )
    tag = 'Lcom/oplus/ocs/camera/common/util/CameraRequestTag;'
    body, k = re.subn(
        rf'^(\.method public takePicture\({tag}[^\n]*\n    \.locals \d+\n)',
        rf'\1\n    invoke-static/range {{p1 .. p1}}, L{PORT}/Photo;->begin({tag})V\n',
        body,
    )
    if n != 2 or k != 1:
        raise ValueError(f'{n} places that build a photo request, {k} beginnings')
    p.write_text(t[:start] + body + t[end:], encoding='utf-8', newline='\n')

    # the callback of the preview: its results are closed soon after, so Photo reads them at once
    n = 0
    for p in device.glob('Camera2Impl$*.smali'):
        t = p.read_text(encoding='utf-8')
        if '"onPreviewMetaArrived"' in t:
            t, k = re.subn(
                r'(\.method public onCaptureCompleted\([^\n]*TotalCaptureResult;\)V\n    \.locals \d+\n)',
                rf'\1\n    invoke-static {{p3}}, L{PORT}/Photo;->preview(Landroid/hardware/camera2/CaptureResult;)V\n',
                t,
            )
            p.write_text(t, encoding='utf-8', newline='\n')
            n += k
    if n != 1:
        raise ValueError(f'{n} places that receive the preview')
    return 'APSClient, Camera2Impl'


def raw_results(root):
    """the values of each photo frame are completed by Raw.java before the SDK sees them"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/device/Camera2Impl$CaptureCallback.smali'
    result = 'Landroid/hardware/camera2/TotalCaptureResult;'
    t, n = re.subn(
        rf'(\.method public onCaptureCompleted\([^\n]*{result}\)V\n    \.locals \d+\n)',
        rf'\1\n    invoke-static {{p3}}, L{PORT}/Raw;->result({result})V\n',
        p.read_text(encoding='utf-8'),
    )
    if n != 1:
        raise ValueError(f'{n} places that receive a photo frame')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'Camera2Impl$CaptureCallback'


def hdr_sessions(root):
    """sessions for photos get one more stream, and each photo is followed by an image for it, see Hdr.java"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/device/Camera2Impl.smali'
    t = p.read_text(encoding='utf-8')
    camera, session = 'Landroid/hardware/camera2/CameraDevice;', 'Landroid/hardware/camera2/CameraCaptureSession;'
    for owner, call, expected in (
        (camera, 'createCaptureSession(Landroid/hardware/camera2/params/SessionConfiguration;)V', 1),
        (session, 'captureBurst(Ljava/util/List;Landroid/hardware/camera2/CameraCaptureSession$CaptureCallback;'
                  'Landroid/os/Handler;)I', 4),
    ):
        name, args = call.replace('createCaptureSession', 'createSession').split('(')
        t, n = re.subn(
            rf'invoke-virtual (\{{[^}}]*\}}), {owner}->{re.escape(call)}',
            lambda m: f'invoke-static {m[1]}, L{PORT}/Hdr;->{name}({owner}{args}',
            t,
        )
        if n != expected:
            raise ValueError(f'{n} places that call {name}')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'Camera2Impl'


def hdr_photos(root):
    """Photos are saved with the gain map that Hdr.java makes. The app has a photo in a hardware buffer or
    as bytes, and writes the buffer if there is one: now the bytes come first."""
    picture = 'Lcom/oplus/camera/picturestore/CameraPicture;'
    buffer = 'Landroid/hardware/HardwareBuffer;'
    (p,) = (p for p in Path(root).glob('smali*/**/*.smali') if b'"updateImage, path: "' in p.read_bytes())
    t = p.read_text(encoding='utf-8')

    # the method that saves a photo, and its names for the photo's fields
    start = t.rindex('\n.method ', 0, t.index('"updateImage, path: "'))
    end = t.index('\n.end method', start)
    method = t[start:end]
    line = r'\n(?:\s*(?:\.line \d+)?\n)*\s*'
    f = re.search(
        rf'iget-object v\d+, v1, {picture}->(\w+):\[B{line}iget-object v\d+, v1, {picture}->(\w+):{buffer}{line}'
        rf'iget-wide v\d+, v1, {picture}->(\w+):J{line}iget-wide v\d+, v1, {picture}->(\w+):J{line}'
        rf'invoke-static/range \{{[^}}]*\}}, L[\w/]+;->\w+\(Landroid/net/Uri;\[B{buffer}JJ\)Z',
        method,
    )
    kind = re.search(
        rf'"updateImage, Invalid pictureFormat: ".{{0,300}}?iget-object v\d+, v1, {picture}->(\w+):{_S}', method, re.S
    )
    photo = '    move-object/from16 v1, p0\n'
    if not f or not kind or method.count(photo) != 1 or int(re.search(r'\.locals (\d+)', method)[1]) < 11:
        raise ValueError('the method that saves a photo looks different')
    data, held, size, time = f.groups()
    method = method.replace(
        photo,
        f"""{photo}
    iget-object v4, v1, {picture}->{data}:[B

    iget-object v5, v1, {picture}->{held}:{buffer}

    iget-wide v6, v1, {picture}->{size}:J

    iget-wide v8, v1, {picture}->{time}:J

    iget-object v10, v1, {picture}->{kind[1]}:{_S}

    invoke-static/range {{v4 .. v10}}, L{PORT}/Hdr;->photo([B{buffer}JJ{_S})[B

    move-result-object v4

    if-eqz v4, :port_unchanged

    iput-object v4, v1, {picture}->{data}:[B

    array-length v4, v4

    int-to-long v4, v4

    iput-wide v4, v1, {picture}->{size}:J

    :port_unchanged
""",
    )
    t = t[:start] + method + t[end:]

    t, n = re.subn(
        rf'(\.method public static \w+\(Landroid/net/Uri;Ljava/io/File;\[B{buffer}J\)Z\n(?:(?!invoke).*\n)*?)'
        rf'(\s+if-eqz v3, (:\w+)\n(?:\s*(?:\.line \d+)?\n)*\s+invoke-virtual/range \{{p3 \.\. p3\}}, {buffer}->isClosed)',
        r'\1\n    if-nez v2, \3\n\2',
        t,
    )
    if n != 1:
        raise ValueError(f'{n} methods that write a photo')

    # the method that all ways to save a photo end in
    t, n = re.subn(
        rf'(\.method public static \w+\(Landroid/net/Uri;\[B{buffer}JJ\)Z\n    \.locals \d+\n)',
        rf"""\1
    invoke-static/range {{p1 .. p6}}, L{PORT}/Hdr;->raw([B{buffer}JJ)[B

    move-result-object p1

    invoke-static/range {{p1 .. p4}}, L{PORT}/Hdr;->size([B{buffer}J)J

    move-result-wide p3
""",
        t,
    )
    if n != 1:
        raise ValueError(f'{n} methods that all photos pass')
    p.write_text(t, encoding='utf-8', newline='\n')
    return f'{data}, {held}, {size}, {time}, {kind[1]}'


def photo_streams(root):
    """modes with raw recipes only ask Photo.needs() before their own rules for the streams of a photo"""
    key = 'Lcom/oplus/ocs/camera/common/surface/SurfaceKey;'
    modes = 'HighPixelMode', 'LongExposureMode'
    for mode in modes:
        p = Path(root) / f'smali/com/oplus/ocs/camera/producer/mode/{mode}.smali'
        t, n = re.subn(
            r'(\.method protected needAddToTarget\([^\n]*\n    \.locals \d+\n(?:    \.param[^\n]*\n(?:        [^\n]*\n)*    \.end param\n)*)',
            rf"""\1
    invoke-static/range {{p2 .. p3}}, L{PORT}/Photo;->needs(Ljava/lang/String;{key})Z

    move-result v0

    if-eqz v0, :mode_rules

    return v0

    :mode_rules
""",
            p.read_text(encoding='utf-8'),
        )
        if n != 1:
            raise ValueError(f'{n} places that choose the streams of {mode}')
        p.write_text(t, encoding='utf-8', newline='\n')
    return ', '.join(modes)


def plain_time_lapse(root):
    """The newer time-lapse picks its frames by the movement of the lens, which the driver reports to
    OnePlus's own camera only: it recorded nothing. The code also has the older one, for phones without it."""
    names = re.compile(r'"com\.oplus\.(camera\.fast\.video\.version|feature\.hyper\.lapse\.support)"')
    n = edit_smali(root, b'.lapse.support"', lambda t, p: names.subn('"not.in.this.port"', t))
    n += edit_smali(root, b'.fast.video.version"', lambda t, p: names.subn('"not.in.this.port"', t))
    return f'{need(n, "time-lapse version")} settings'


def slow_motion_rates(root):
    """The driver runs the sensor at 240 frames per second and more for OnePlus's own camera only. Any other
    app that asks for them gets 120, each of them repeated. Streams.offered() says what stays in the menu."""
    (p,) = Path(root).glob('smali*/com/oplus/camera/ui/menu/PreferenceMenuOptionInfo.smali')
    t = p.read_text(encoding='utf-8')
    # for each entry: v9 = the entry, v9.a = the key of the option, v9.b = v10 = its value; v11 is free here
    t, n = re.subn(
        r'(    iput-object v10, v9, (L[\w/]+;)->b:Ljava/lang/String;\n)',
        rf"""\1
    iget-object v11, v9, \2->a:Ljava/lang/String;

    invoke-static {{v11, v10}}, L{PORT}/Streams;->offered(Ljava/lang/String;Ljava/lang/String;)Z

    move-result v11

    if-eqz v11, :not_offered
""",
        t,
    )
    t, k = re.subn(
        r'(    add-int/lit8 v7, v7, 0x1\n(?:\s*(?:\.line \d+)?\n)*    goto(?:/16)? :goto_9\n)',
        r'    :not_offered\n\1',
        t,
    )
    if (n, k) != (1, 1):
        raise ValueError(f'{n} places for the values of an option, {k} ends of the loop')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'PreferenceMenuOptionInfo'


def driver_flash(root):
    """The engine decides on the automatic flash for its own series of raw photos. Ours is one photo by the
    driver, so the driver's word counts, as on phones without that series."""
    names = re.compile(r'"com\.oplus\.precapture\.flash\.support"')
    n = edit_smali(root, b'.precapture.flash.support"', lambda t, p: names.subn('"not.in.this.port"', t))
    return f'{need(n, "flash decision")} settings'


def no_statistics(root):
    """The app and the SDK report each use to ColorOS's statistics service, each with its own copy of
    OnePlus's library: the calls into it do nothing here."""
    body = {'V': '    .locals 0\n\n    return-void\n', 'Z': '    .locals 1\n\n    const/4 v0, 0x0\n\n    return v0\n'}

    def edit(t, p):
        return re.subn(
            r'(\.method public (?:static |final |synchronized )*(?:init|on[A-Z]\w*)\([^)]*\)([VZ])\n)[\s\S]*?(\.end method)',
            lambda m: m[1] + body[m[2]] + m[3],
            t,
        )

    n = edit_smali(root, b'statistics/OplusTrack;\n.super', edit)
    return f'{need(n, "statistics calls")} methods'


def any_gallery(root):
    """The picture of the last photo opens in the gallery app that the user picked, see Gallery.java. The
    way into OnePlus's own gallery, which is closed to other apps, is never taken."""
    (p,) = Path(root).glob('smali*/com/oplus/camera/helper/GalleryHelper.smali')
    t = p.read_text(encoding='utf-8')
    head, call, rest = t.partition('LosGalleryFallback;->open(')
    # two conditions skip the call: "OnePlus's gallery is there" and a debugging switch
    start = head.rindex('Lcom/oplus/camera/util/Util;->')
    tail, n = re.subn(r'    if-nez v\d+, :\w+\n', '', head[start:])
    if not call or n != 2:
        raise ValueError(f"{n} conditions for OnePlus's gallery")
    p.write_text(head[:start] + tail + call + rest, encoding='utf-8', newline='\n')

    for path, pattern, new in (
        (
            'helper/LosGalleryFallback',
            r'invoke-virtual (\{p0, v0\}), Landroid/app/Activity;->startActivity\(Landroid/content/Intent;\)V',
            rf'invoke-static \1, L{PORT}/Gallery;->open(Landroid/app/Activity;Landroid/content/Intent;)V',
        ),
        (
            'helper/LosGalleryFallback',
            r'(    sput-object p0, .*->sPendingAct:Landroid/app/Activity;\n)',
            rf'\1    invoke-static {{}}, L{PORT}/Gallery;->await()V\n',
        ),
        (
            'MyApplication',
            r'(    invoke-super \{p0\}, Landroid/app/Application;->onCreate\(\)V\n)',
            rf'\1\n    invoke-static {{p0}}, L{PORT}/Gallery;->start(Landroid/app/Application;)V\n',
        ),
    ):
        (p,) = Path(root).glob(f'smali*/com/oplus/camera/{path}.smali')
        t, n = re.subn(pattern, new, p.read_text(encoding='utf-8'))
        if n != 1:
            raise ValueError(f'{n} places in {path}')
        p.write_text(t, encoding='utf-8', newline='\n')

    # A photo that isn't saved yet opens as soon as it is. Photos are saved right away here, and the module
    # hears of photos that are finished later only.
    saved = re.compile(
        r'("CameraTest Picture Save End, .{0,1500}?iget-object (v\d+), v\d+, '
        r'Lcom/oplus/camera/picturestore/CameraPicture;->\w+:Landroid/net/Uri;\n)',
        re.S,
    )
    fallback = 'Lcom/oplus/camera/helper/LosGalleryFallback;'
    n = edit_smali(
        root,
        b'"CameraTest Picture Save End, ',
        lambda t, p: saved.subn(rf'\1\n    invoke-static {{\2}}, {fallback}->onFinalSaved(Landroid/net/Uri;)V\n', t),
    )
    if n != 1:
        raise ValueError(f'{n} places that save a photo')
    return 'GalleryHelper, LosGalleryFallback, MyApplication, saved photos'


def _switch_off(root, name):
    """the app gets "false" wherever it reads this setting"""
    setting = re.compile(
        rf'(const-string [vp]\d+, "{re.escape(name)}"\n'
        r'(?:(?!const-string|move-result).*\n)*?.*Lcom/oplus/camera/configure/CameraConfig;->\w+\(.*\)Z\n'
        r'(?:\s*(?:\.line \d+)?\n)*    move-result )([vp]\d+)\n'
    )
    n = edit_smali(root, f'"{name}"'.encode(), lambda t, p: setting.subn(r'\1\2\n    const/16 \2, 0x0\n', t))
    return f'{need(n, "places")} places'


def no_embedded_gallery(root):
    """On ColorOS the camera keeps OnePlus's gallery ready inside its own window. That takes a permission
    only the ROM's apps get, and without it the camera crashes when it closes."""
    return _switch_off(root, 'com.oplus.camera.integration.ui.support')


def plain_live_photo(root):
    """The video of a live photo goes through a stabiliser that needs the driver's gyro data. Other apps don't
    get those: no picture came out of it, and the photo that waited for the video was never saved."""
    return _switch_off(root, 'com.oplus.camera.livephoto.enable.eis')


def live_photo_preview(root):
    """a preview for 4K live photos that the driver offers; without any there was no picture at all"""
    name = 'com.oplus.high.livephoto.back.previewsize'
    size = re.compile(
        rf'(const-string [vp]\d+, "{re.escape(name)}"\n(?:\s*(?:\.line \d+)?\n)*    invoke-static \{{[vp]\d+\}}, )'
        r'Lcom/oplus/camera/configure/CameraConfig;->\w+\('
    )
    n = edit_smali(root, name.encode(), lambda t, p: size.subn(rf'\1L{PORT}/Streams;->livePhotoPreview(', t))
    if n != 2:
        raise ValueError(f'{n} places with the preview size')
    return f'{n} places'


def live_photo_ends_at_the_tap(root):
    """A tap on the photo ends its video, see await() in Gallery.java"""
    timer = re.compile(
        r'("readData, first readData call\."\n(?:(?!\.end method).*\n)*?'
        r'    invoke-interface \{v\d+, v\d+, v\d+, (v\d+)\}, L[\w/$]+;->\w+\(JLjava/lang/Runnable;\)V\n)'
    )
    n = edit_smali(
        root,
        b'"readData, first readData call."',
        lambda t, p: timer.subn(rf'\1\n    invoke-static {{\2}}, L{PORT}/Gallery;->clip(Ljava/lang/Runnable;)V\n', t),
    )
    count = re.compile(
        r'(    iget (v\d+), (v\d+), (L[\w/$]+;->\w+:I)\n)'
        r'((?:(?!    iget |\.end method).*\n)*?    if-lt \2, v\d+, :\w+\n(?:(?!\.end method|const-string).*\n)*?'
        r'    const-string v\d+, "onIdleTimeout, try stop capture)'
    )
    m = edit_smali(
        root,
        b'"onIdleTimeout, try stop capture',
        lambda t, p: count.subn(
            rf'\1\n    invoke-static {{\2}}, L{PORT}/Gallery;->waits(I)I\n\n    move-result \2\n\n    iput \2, \3, \4\n\5', t
        ),
    )
    if (n, m) != (1, 1):
        raise ValueError(f'{n} timers, {m} counters')
    return 'idle timer'


def work_files(root):
    """The videos of live photos, before they become part of the photo, and other work files lie in hidden
    folders of the shared Pictures, where Android lets an app put nothing but pictures."""
    shared = re.compile(
        r'(sget-object [vp]\d+, Landroid/os/Environment;->DIRECTORY_PICTURES:Ljava/lang/String;\n'
        r'(?:\s*(?:\.line \d+)?\n)*    invoke-static \{[vp]\d+\}, )'
        r'Landroid/os/Environment;->getExternalStoragePublicDirectory\('
    )
    n = edit_smali(
        root, b'DIRECTORY_PICTURES', lambda t, p: shared.subn(rf'\1L{PORT}/Port;->workFolder(', t)
    )
    if n != 3:
        raise ValueError(f'{n} work folders')
    return f'{n} folders'


def no_scanner_app(root):
    """OnePlus's scanner app opens for OnePlus's own apps only: no tile for it. Text mode straightens
    documents too, without that app."""
    def edit(t, p):
        return re.subn(
            r'(\.method public static final isScannerSupport\(Landroid/content/Context;\)I\n)[\s\S]*?\n(\.end method)',
            r'\1    .locals 1\n\n    const/4 v0, 0x0\n\n    return v0\n\2',
            t,
        )

    n = edit_smali(root, b'Lcom/oplus/base/ocrscanner/oseesdk/OseeSdk;\n.super', edit)
    return f'{need(n, "scanner checks")} method'


def raw_colours(root):
    """each frame and each finished DNG file of a raw photo pass through Dng.java, which completes them"""
    consumer = Path(root) / 'smali/com/oplus/ocs/camera/consumer'
    param = 'Lcom/oplus/ocs/camera/consumer/apsAdapter/adapter/ApsCaptureParam;'
    for name, pattern, new in (
        (
            'apsAdapter/algorithm/FullApsImpl',
            rf'(\.method public addFrameBuff\({param}[^\n]*\n    \.(?:locals|registers) \d+\n)',
            rf'\1\n    invoke-static {{p1}}, L{PORT}/Dng;->frame({param})V\n',
        ),
        (
            'apsAdapter/algorithm/FullApsImpl',
            r'(\.method public processImages\(\[Ljava/lang/String;\[Ljava/lang/String;[^\n]*\n    \.(?:locals|registers) \d+\n)',
            rf'\1\n    invoke-static {{p1}}, L{PORT}/Dng;->photo([Ljava/lang/String;)V\n',
        ),
        (
            'ApsProcessor',
            r'(\.method public onRawReceived\([^\n]*\n    \.(?:locals|registers) \d+\n)',
            rf'\1\n    invoke-static {{}}, L{PORT}/Dng;->written()V\n',
        ),
    ):
        p = consumer / f'{name}.smali'
        t, n = re.subn(pattern, new, p.read_text(encoding='utf-8'), flags=re.S)
        if n != 1:
            raise ValueError(f'{n} places in {name}')
        p.write_text(t, encoding='utf-8', newline='\n')
    return 'FullApsImpl, ApsProcessor'


def offered_streams(root):
    """a mode leaves out the streams that the camera service would refuse, see Streams.java"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/mode/BaseMode.smali'
    t = p.read_text(encoding='utf-8')
    t, n = re.subn(
        r'(->getSurfaceWrapper\([^\n]*\)(L[^;]*/SurfaceWrapper;)\s+(?:\.line \d+\s+)*move-result-object (v\d+)\s+'
        r'(?:\.line \d+\s+)*if-eqz \3, (:\w+)\n)(?=\s+(?:\.line \d+\s+)*invoke-virtual \{v\d+, \3\}, '
        r'Ljava/util/LinkedList;->add)',
        rf'\1\n    invoke-static {{\3}}, L{PORT}/Streams;->offered(\2)Z\n\n    move-result v1\n\n    if-eqz v1, \4\n',
        t,
    )
    if n != 1:
        raise ValueError(f'{n} places that add a stream')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'BaseMode'


def full_size_streams(root):
    """a stream of a size that no ordinary app gets has the driver's largest one, see Streams.java"""
    p = Path(root) / 'smali/com/oplus/ocs/camera/producer/decision/SurfaceDecision.smali'
    t = p.read_text(encoding='utf-8')
    t, n = re.subn(
        r'(    invoke-static \{\}, (L[^;]*/surface/)SurfacePool;->getInstance\(\)[^\n]*\n'
        r'(?:\s*(?:\.line \d+)?\n)*    move-result-object v\d+\n(?:\s*(?:\.line \d+)?\n)*'
        r'    invoke-virtual \{v\d+, (v\d+)\}, [^\n]*;->createImageReader\()',
        rf'    invoke-static {{\3}}, L{PORT}/Streams;->fit(\2SurfaceWrapper;)V\n\n\1',
        t,
    )
    if n != 1:
        raise ValueError(f'{n} places that make a reader')
    p.write_text(t, encoding='utf-8', newline='\n')
    return 'SurfaceDecision'


def readable_log(root):
    """OnePlus scrambles the camera's log; without that, a user's log is of use"""
    start = re.compile(r'(\n\.method public static \w+\(Z\)V\n    \.locals \d+\n)(?=(?:(?!\n\.end method)[\s\S])*?->setEncryptEnable\(Z\))')
    n = edit_smali(root, b'->setEncryptEnable(Z)', lambda t, p: start.subn(r'\1\n    const/4 p0, 0x0\n', t))
    return f'{need(n, "setEncryptEnable")} switches'


# ---------------------------------------------------------------- packaging


def classes(root):
    """class files by their path below smali*/"""
    return {p.relative_to(d).as_posix(): p for d in Path(root).glob('smali*') for p in d.rglob('*.smali')}


def drop_shadowed(root, *earlier):
    """classes that another part of the APK defines first are never used"""
    mine = classes(root)
    gone = [mine[c] for c in set().union(*(classes(e) for e in earlier)) & set(mine)]
    for p in gone:
        p.unlink()
    return f'{len(gone)} classes'


def manifest(root):
    p = Path(root) / 'AndroidManifest.xml'
    t = p.read_text(encoding='utf-8')
    names = provider_names(t)

    def sub(pattern, repl, count=None):
        nonlocal t
        t, n = re.subn(pattern, repl, t)
        if n != count if count else not n:
            raise ValueError(f'{n} x {pattern} in the manifest')

    sub(r'"androidx\.core\.app\.CoreComponentFactory"', f'"{PORT.replace("/", ".")}.PortFactory"', 1)
    sub(
        r'(android:authorities=")([^"]*)',
        lambda m: m[1] + ';'.join(names.get(a, a) for a in m[2].split(';')),
    )
    sub(
        r'(<(?:uses-)?permission android:name="|android:(?:permission|readPermission|writePermission)=")([^"]*)',
        lambda m: m[1] + names.get(m[2], m[2]),
    )
    sub(rf'(android:taskAffinity="){re.escape(STOCK)}', rf'\1{NAME}')
    sub(r'<original-package [^>]*/>', '', 1)
    # shared libraries of the ROM would win over the patched copy inside the APK
    sub(r'<uses-library [^>]*"com\.oplus\.camera\.unit\.sdk"[^>]*/>', '', 1)
    sub(r'android:label="@string/camera_app_name"', f'android:label="{LABEL}"')
    # since Android 12 an app gets the vendor's public libraries only if it names them
    for lib in sorted(N.PUBLIC_VENDOR):
        if f'<uses-native-library android:name="{lib}"' not in t:
            t = t.replace(
                '</application>',
                f'<uses-native-library android:name="{lib}" android:required="false"/></application>',
            )
    p.write_text(t, encoding='utf-8', newline='\n')
    # aapt2 renames the package; class names in the manifest are complete already
    y = Path(root) / 'apktool.yml'
    s = y.read_text(encoding='utf-8')
    s, n = re.subn(r'(?m)^packageInfo:\n', f'packageInfo:\n  renameManifestPackage: {NAME}\n', s)
    if n != 1:
        raise ValueError('packageInfo in apktool.yml')
    # the engine's libraries use a function that Android 15 lacks; the OnePlus 15 began with 16
    s, n = re.subn(r'(?m)^(  minSdkVersion: )35$', rf'\g<1>{MIN_SDK}', s)
    if n != 1:
        raise ValueError('minSdkVersion in apktool.yml')
    y.write_text(s, encoding='utf-8', newline='\n')
    return f'{NAME}, {len(names)} providers and permissions'

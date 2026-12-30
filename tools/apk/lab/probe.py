"""LAB ONLY: the calls to Probe.java, for `build_apk.py --probe`. See README.md in this folder."""

import re
from pathlib import Path

from code_patches import PORT

PROBE = f'L{PORT}/Probe;'
PROXY = 'Lcom/oplus/ocs/camera/metadata/parameter/CaptureRequestBuilderProxy;'


def _after(p, call, new):
    """one more call right after the port's own, with the same argument"""
    t, n = re.subn(rf'(    invoke-static (\{{\w+\}}), L{PORT}/{re.escape(call)}\n)',
                   rf'\1\n    invoke-static \2, {PROBE}->{new}\n', p.read_text(encoding='utf-8'))
    if n:
        p.write_text(t, encoding='utf-8', newline='\n')
    return n


def probe_calls(root):
    """every request, result and plan also goes through Probe.java; after all other changes to the SDK"""
    sdk = Path(root) / 'smali/com/oplus/ocs/camera'
    device = sdk / 'producer/device'
    p = device / 'Camera2Impl.smali'
    t = p.read_text(encoding='utf-8')
    start = t.index('.method public takePicture(')
    end = t.index('.end method', start)
    counts = {'preview': 0, 'photo': 0}

    def call(m):
        kind = 'photo' if start <= m.start() < end else 'preview'
        counts[kind] += 1
        return f'    invoke-static{m[1] or ""} {m[2]}, {PROBE}->{kind}({PROXY})V\n\n{m[0]}'

    t = re.sub(rf'    invoke-virtual(/range)? (\{{[^}}]*\}}), {PROXY}->build\(', call, t)
    if counts['photo'] != 2 or not counts['preview']:
        raise ValueError(f'places that build requests: {counts}')
    p.write_text(t, encoding='utf-8', newline='\n')

    result = 'Landroid/hardware/camera2/{}CaptureResult;)V'
    places = {
        'plan': _after(sdk / 'consumer/apsAdapter/APSClient.smali', 'Photo;->plan(Ljava/util/Map;)V', 'plan(Ljava/util/Map;)V'),
        'seen': sum(_after(f, 'Photo;->preview(' + result.format(''), 'seen(' + result.format(''))
                    for f in device.glob('Camera2Impl$*.smali')),
        'taken': _after(device / 'Camera2Impl$CaptureCallback.smali', 'Raw;->result(' + result.format('Total'),
                        'taken(' + result.format('Total')),
    }
    if set(places.values()) != {1}:
        raise ValueError(f'places for the probe: {places}')
    return f'{counts["preview"]} preview requests, {counts["photo"]} photo requests'

# Lab: a probe for two exposures at once

**Never release an APK that was built with it.** It asks the camera driver for things that it may answer with a crash.
An ordinary build has none of this code. `--base` refuses an APK with the probe.

The question: does the driver take raw frames with two exposures if a request asks for them?

Add `--probe` to the full build (with firmware). There are two kinds, to tell causes apart:

| | streams | file |
| --- | --- | --- |
| `--probe tags` | as in the ordinary APK | `OplusCam-LAB-probe-tags.apk` |
| `--probe streams` | also the raw streams with two exposures that `image_streams()` leaves out, but not in Portrait, Master, Hi-Res and Long exposure | `OplusCam-LAB-probe-streams.apk` |

Both work in `out/work-probe`. With `--keep-code` the second one is quick.

## What it changes

It reads `/sdcard/Android/data/dev.opluscam.app/files/probe.txt` once, when the app starts. Without the file it only logs.

```
# a line for each change
r.NAME=8         a request value; several with commas; b:, l: or f: before them if they aren't whole 32-bit numbers
r.NAME[0]=8      only this element, the others stay as they are
p.KEY=50         an entry of the engine's plan for a photo, without "previewdecision_"; only raw photos in Photo
auto_exposure=1  the driver exposes the photo's frames, which Raw.java otherwise mostly does by hand
```

Request values go into every request, of the session, the preview and photos, in every mode: stay in Photo, at 1x.
Change `p.feature_type` last: the engine may crash on frames of another kind than it expects.

If the app doesn't open any more, delete the file and stop the app.

## What it logs

`adb logcat -s OplusCamProbe OplusCamPort`

- `NOT UNDERSTOOD` or `NOT SET`: the test is not valid. `now null`: it couldn't be read back, so look at `dumpsys media.camera`.
- Every value of a frame about sensor modes and exposures. One that the probe asked for may only be an echo.
- For each photo frame, `the driver reports TWO EXPOSURES` or `no sign of two exposures`. Only the driver's states of its
  exposure control and its record of the exposures count, and only if the probe didn't write them.
- `OplusCamPort: not offered by the driver`: a stream was left out again, so `streams` tested no more than `tags`.

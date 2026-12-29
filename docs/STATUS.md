# What was tested, and how

Four levels, from strong to weak:

- **phone**: seen on a OnePlus 15 (ColorOS `11.C.86`, Android 17, locked bootloader), 2026-12-22, with v0.2-beta
- **PC**: the same code on real data that was recorded on that phone
- **emulator**: Google's Android emulator, which has no OnePlus driver
- **no**: not tested

**v0.3.1-beta (2026-12-28) was tried by hand on a OnePlus 15 (`CPH2749_17.0.1.203`, Android 17) from a fresh
installation: it passed. The modes were not gone through one by one, so the table still says what was seen with v0.2-beta.
No version with the new colour order has run on LineageOS yet.** To test all modes on
one: `python3 tools/apk/device_test.py --out out/device`. It writes a table of all
modes that the camera offers there, also of those that nobody has looked at so far.

## Features

"Limits" are differences from the stock camera. Those marked *driver* can't be removed by an app: Android or the
camera driver keep the function for the system's camera ([why](APK.md#what-still-comes-from-the-rom)).

| Feature | Stock camera | This app | Limits | Tested |
| --- | --- | --- | --- | --- |
| Photo, all lenses | raw frames merged, developed by a camera service | the same merge, developed on the GPU | no frames with two exposures at once: less detail in very bright parts at 1x (*driver*) | phone |
| Ultra HDR | gain map, half the photo's rows and columns | the same size since 2026-12-28, a quarter before | none in Long exposure | phone (before), PC (file layout) |
| Night | raw merge | the same | | phone |
| Portrait | depth from two lenses | depth from one lens | rear: blurs only behind people (*driver*) | phone, not with a real person |
| Hi-Res | 50 megapixels | enlarged from 12 | less detail (*driver*) | phone |
| Master, DNG | 10-bit, own tones; raw | 8-bit, driver's tones; raw | (*driver*) | phone |
| Long exposure | raw frames | frames developed by the driver | (*driver*) | phone |
| Shutter held down | raw frames | developed by the driver | noise | phone |
| Live photo | stabilised | not stabilised | needs the driver's gyro data; an own stabiliser with Android's gyroscope is possible, not built | phone |
| Text, Tilt-Shift, Panorama, Dual-view | | the same | no document scanner tile | phone |
| Video, Pro video | | the same | 4K at 120, Dolby Vision, LOG, super steady: no | phone (basic) |
| Slow motion | 120, 240, 480 | 120, not in 720p | the driver repeats frames above 120 (*driver*) | phone |
| Time-lapse | newer way, by lens movement | older way | no hyperlapse (*driver*) | phone |
| Underwater | | opens | | phone (opened only) |
| Zoom | overview picture at high zoom | without it | (*driver*) | phone |
| Imported looks (LUT), presets, watermarks | kept in a folder of the system | own folder | could not be saved before 2026-12-28 | emulator: the folder is used and outlasts a new set-up; the features: no |
| Sticker, XPAN, Movie, Macro, Food, Fisheye and others whose names are in the app | depends on the model | unknown | may belong to other models | no |
| HEIF, QR codes, gesture and volume-key shutter, location, tile, lock screen, use by other apps | | unknown | | no |

## Phones and ROMs

| | Result | Tested |
| --- | --- | --- |
| ColorOS, Android 17 | works | phone: `CPH2745` 11.C.86 (v0.2-beta), `CPH2749` 17.0.1.203 (v0.3.1-beta) |
| OxygenOS, other regions | the same driver and the same files in the APK; region settings are read from the ROM | no |
| LineageOS 24 (its own camera driver files are OnePlus's) | v0.2-beta: a user reported **blue pictures**. The engine took red for blue, see below. Fixed on 2026-12-28 | PC: OnePlus's engine library with buffers described as LineageOS does; not on a phone |
| Other custom ROMs with OnePlus's camera driver | **v0.2-beta can't start** where the class `OplusFeatureConfigManager` is missing (LineageOS has it). Fixed: with no OnePlus part in the system at all, the app, the engine's libraries and the camera's screen start | emulator, Android 16; not with a camera driver |
| ROM or phone without that driver | a notice instead of a crash | emulator, Android 15 and 16 |
| Android 15 | refused by the installer since 2026-12-28. The engine needs `AIBinder_Class_setTransactionCodeToFunctionNameMap`, which came with Android 16; the OnePlus 15 never had 15 | emulator |
| Android 18 beta | access to the framework and the files work | emulator |
| Kernels with 16 KB pages | don't work: OnePlus's libraries are made for 4 KB | emulator |

All native libraries were also checked by program: with the libraries of Android 16, every function that they need
exists, apart from those of Qualcomm's public DSP libraries, which the emulator lacks.

### Blue pictures on LineageOS

For a picture whose format (`YUV_420_888`) leaves the order of the colours open, the engine looked into the private
record of ColorOS's allocator. LineageOS's allocator keeps the picture's width in that place. The engine then fell back
to "blue first", but these pictures have red first, on both ROMs.

Every photo is such a picture on its way: the port's image step writes it (red first, as the ROM says), and the engine
reads it again to turn it and make the JPEG file. So all modes are affected, Photo as well as those that the driver
develops. Now both ask the ROM in the same way. No other bundled library reads that record at a fixed place (all 13 that
get hold of one were searched). The root module for LineageOS isn't affected: there the ROM's service writes the picture.

## Picture quality

Photos of the same scenes with both cameras, indoors, from 2026-12-22. The engine's pictures for six of them were
recorded on the phone, so the last step can run on a PC with the same GPU program, before and after a change. **The
numbers below come from there, not from new photos.**

| Scene | Colour and brightness, median error (CIEDE2000) | Contrast of details of 2 to 8 pixels, distance from the stock camera (log2) |
| --- | --- | --- |
| main lens, 1 | 3.45, now 1.74 | 0.30, now 0.08 |
| main lens, 2 | 3.21, now 3.03 | 0.68, now 0.41 |
| main lens at 2x | 4.04, now 3.24 | 0.22, now 0.07 |
| main lens, cut to 3.5x | 3.85, now 2.57 | 0.26, now 0.07 |
| ultrawide | 3.46, now 3.51 | 0.22, the same |
| tele | 2.54, now 2.59 | 0.27, now 0.25 |

What changed, "before" being v0.2-beta:

- **Main lens:** brighter middle tones, less brightening of dark scenes, more local contrast. Before they were used, the
  tone values were tried on groups of scenes that they were not taken from: 3.42 became 2.69 on average, over seven scenes.
  The table itself is with values from all scenes.
- **All lenses:** strong reds no longer turn orange, dark colours stay colours, and noise in dark even places is 3 to
  17 % lower. Hard edges get no more of a glow than before.

Tried and left out, because it was no better on other scenes: a sharpening filter learned from the stock camera's
photos, other ways to enlarge at zoom, a colour correction, one rule for the brightness of all lenses.

- **Tele:** ours keeps fine structure that the stock camera smooths away, so it was not made more alike.
- **Ultrawide:** the two photos of the scene don't match well enough for more.
- **Files** are larger than the stock camera's, because they are saved with JPEG quality 100.
- **People, sunshine, strong greens and blues, moving things:** not compared. All scenes are from one evening and one
  room, so the main lens needs a check outdoors first of all.

## Open, by importance

1. Run `device_test.py` on a OnePlus 15 with the present code, then on a custom ROM.
2. Compare photos outdoors; more scenes with ultrawide and tele.
3. A report from the phone (long-press the icon, **Report**) shows whether the driver offers more than is used: pictures with
   every pixel, two lenses at once, data of the lens stabiliser, Android's video stabilisation. These decide about
   better Hi-Res, Portrait and live photos.
4. Stabilise the video of live photos with Android's gyroscope.
5. OnePlus and OPPO had a programme for other apps, CameraUnit. Whether it still takes apps and knows the
   OnePlus 15 could not be found out; only they can open what the driver keeps to itself.

## Changes in v0.3.1-beta

- v0.3-beta said "needs OnePlus's own camera driver" on every phone, also on a OnePlus 15: it looked for the driver's
  values in Android's common list, but each camera has a list of its own. A OnePlus 15 is never kept out now.
- First start of a fresh installation: the app asks for photos, videos and the microphone. OnePlus's code doesn't, since
  the ROM gives these to its own camera, and it stopped with "Turn on Photos & videos permission".

## Changes in v0.3-beta

- Red and blue in the right order on LineageOS and other ROMs with another allocator.
- Start on ROMs without ColorOS's framework; a notice without the driver; Android 16 as the minimum.
- A second photo soon after the first no longer gets the first one's exposure, and a photo's frames keep the
  plan they began with.
- A driver that lacks one value no longer costs the others.
- Imported looks, presets and watermarks have a folder that the app can write to.
- Picture quality as above. HDR: larger gain maps.
- `Report` in the icon's menu, `--base`, `device_test.py`, `compare_photos.py`.

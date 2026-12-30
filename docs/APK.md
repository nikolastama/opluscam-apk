# The camera as one ordinary APK (experimental)

`tools/apk/build_apk.py` packs OnePlus's camera app, its SDK, its processing engine and the engine's
models into a single APK. It needs no root, no module and no flashing. It is called `dev.opluscam.app`,
so it installs next to the stock camera of OxygenOS and ColorOS and on custom ROMs. There is no setup:
Android's installer unpacks everything, and the camera asks for its permissions itself. At the first
start it also asks which gallery app should open when you tap the picture of the last photo. "Gallery app"
in the menu of the camera's icon (long press) asks again.

**Status: works on a OnePlus 15 with the stock firmware (ColorOS, Android 17, locked bootloader).** On
LineageOS its pictures were blue; the fix has not run on a phone yet. [STATUS.md](STATUS.md) says what was tested. The log lines to look for carry the tag `OplusCamPort`.

This is not a clean-room camera: the app, the engine and the models are OnePlus's files. The scripts
here are this project's; the APK is not, so it stays out of the repository.

## What still comes from the ROM

An app can bring its own code, libraries and models, but not a camera driver. The driver (camera HAL),
the camera service and the security policy are the ROM's, and Android doesn't let an app replace them.
So the ROM needs OnePlus's own driver for this phone, as OxygenOS, ColorOS and the LineageOS builds
with ColorOS blobs have. Nothing else of the stock camera is used.

Without that driver nothing works, so `Check.java` looks for values that only OnePlus's driver has. If there are
none, the camera's screens are replaced by a notice. `Report.java` writes down what the driver offers.

The driver treats an ordinary app differently from OnePlus's own, and no app can change that. This is
what follows from it, and what the port does about it:

| Closed to ordinary apps | Instead |
| --- | --- |
| the service that turns raw frames into images, the last step after OnePlus's engine has merged them | a library of the port with the same interface, which does this step on the phone's GPU (`isp/`, see below). For Master, Hi-Res, Long exposure and a held shutter button the driver develops the photo (`Photo.java`) |
| the exposure and the extra values that the driver gives the stock camera's raw frames | set and filled in by the port (`Raw.java`) |
| raw frames with two exposures at once | a series of frames, with darker ones where the engine plans them. In scenes with very bright parts at 1x, those have less detail than the stock camera's |
| pictures without tones and colours applied | Master's own look is left out where it would come on top of the driver's (`master_tones()`) |
| 10-bit photos, from which the stock camera makes its HDR photos | the port makes the gain map of an Ultra HDR photo (`Hdr.java`): for photos from raw frames from the light in the picture, as the stock camera's maps have it; for others from a small HLG image that the driver takes right before the photo. Master makes its own. No gain map: Long exposure |
| photos with every pixel of the sensor (50 megapixels, 32 in front) | four pixels merged into one, 12 and 8 megapixels; the engine enlarges the photo to the size of the stock camera, but it has less detail in Hi-Res (`Streams.fit()`) |
| the gyroscope data that steady the video of a live photo | the video isn't stabilised (`plain_live_photo()`) |
| slow motion at 240 and 480 frames per second: the driver runs the sensor at 120 and repeats each frame | the menu offers 120 only (`Streams.offered()`) |
| the second lens as a depth measure in Portrait | depth from one lens, as with the front camera (`Portrait.java`) |
| the movement of the lens, which the newer time-lapse and hyperlapse need | the older time-lapse of phones without it |
| colour data for raw photos (DNG) | OnePlus's tables, from the APK (`Dng.java`) |
| the small overview picture at high zoom: the driver sends no frames for it and then finishes no photo | left out (`image_streams()`) |
| OnePlus's gallery inside the camera's window | the gallery app that the user picked (`Gallery.java`). A tap on a live photo that is still being recorded ends its video there, so the photo opens right away (`live_photo_ends_at_the_tap()`) |
| OnePlus's scanner app | no tile for it; Text mode straightens documents by itself |
| brightness boost, screen control, system settings and properties | refused calls are logged and ignored (`Safe.java`) |

Raw photos (DNG) carry no small preview image.

OnePlus's HEIF converter and writer need Android's internals; the Java HEIF path is used, as in the
[root module](https://github.com/nikolastama/oplus-camera-los). OnePlus's usage statistics are off.

## How it works

| On the stock ROM | In the APK |
| --- | --- |
| package `com.oplus.camera` | `dev.opluscam.app`; the SDK and the camera service are still told the stock name (`code_patches.py`) |
| SDK and framework classes are shared libraries | dex files in front of the app's own; classes that are there twice are dropped |
| libraries and models for steps that never run here (Hi-Res from raw frames, depth from two lenses) | left out: `UNUSED_LIBS`, `UNUSED_DATA` in `build_apk.py` |
| libraries, models and tables on `/odm` and `/system_ext` | all in the APK's `lib/` folder under names that Android's installer unpacks, equal files once; `Port.prepare()` links them to the names the engine expects |
| `/odm/etc/camera`, `/odm/lib64`, `/odm/lib/rfsa/adsp` in the native code | file descriptors 0, 1 and 2, opened before any of the camera's code runs (`native.py`) |
| vendor library loading (`android_load_sphal_library`) | `dlopen` |
| work files in hidden folders of the shared Pictures | in the app's own folder (`Port.workFolder()`) |
| hidden framework methods, allowed by a system file | allowed at start (`HiddenApi.java`) |
| ColorOS's own framework classes | bundled; for the few that aren't, `guard.py` gives every call an answer. `widen()` in it sends a missing class to the camera's own code for a missing method |
| imported looks (LUT), presets and watermarks in `/data/vendor/camera_process` | `files/kept/process`, which stays when the app is updated (`vendor_data()`) |
| the memory of pictures, as ColorOS's allocator describes it: the engine read the order of red and blue from its private record | asked in a way that also knows LineageOS's allocator (snapalloc), and otherwise measured (`camApsBufferGetPixelFormat()` in `isp/image.cpp`) |
| values of a frame that the driver always has | each is asked for by itself, so that a driver without one of them loses only that (`Values.java`) |

### From raw frames to a photo

1. The camera sends the engine's series of raw frames. `Raw.java` sets their exposure: normal frames get the
   light that the driver gives the stock camera. How long they are exposed in dim light depends on the lens, on how
   still the phone is held, and on whether something moves (`Exposure.java`, after the times that the stock camera
   chose). Darker ones are exposed by hand. The results get the values that the engine looks for: step, gain, colours, zoom.
2. OnePlus's engine merges the frames into a 10-bit picture (`libarcsoft_turbo_hdr_raw.so` and others).
   The engine's plan names the merge (`turboraw_scene`): 1 and 4 are the daytime one, 2 and 3 are Super Night
   (`libarcsoft_turbo_fusion_raw_super_night.so`), which also chooses the frame that the others are aligned to.
   `Photo.java` leaves that choice alone.
3. The engine hands that picture to the camera service for the last step. `native.py` changes the engine's
   library so that it asks `libport_isp.so` instead, which is built from `isp/`. It never talks to the real
   service. The step takes about 0.1 s: crop and zoom, noise in brightness and
   colour, tones, sharpness (where a photo is enlarged, between pixels of the sensor instead of the file) and
   local contrast (values for the main lens in `MAIN`), 8 bits without banding.
4. The engine does the rest: faces, filters, depth, watermark, JPEG.

The tones (`TARGET` and `CURVE` in `isp/develop.cpp`) were measured, from photos of the same scenes with both
cameras. All of these were taken indoors, by lamp light and by daylight from a window. There, the brightness is
within a few levels of the stock camera's. In sunshine it has not been compared yet, nor with strong greens and blues.

The build stops if a library can't be linked, the engine is missing, or a file has a name that Android
wouldn't unpack.

Size: the installer can only read ordinary zip compression. One solid xz archive would make the APK
about a quarter smaller, but the app would have to unpack everything itself at the first start.

## Build

You need:

- the ColorOS firmware `CPH2745_11.C.86` for the OnePlus 15, with the partitions `my_product`, `odm`,
  `system_ext`, `system` and `vendor` extracted (any payload dumper that extracts the images works)
- Python 3.12, and a JDK 17 with `java` on the `PATH`
- [apktool](https://apktool.org) 2.12 or newer
- the Android SDK's build-tools, platform 35 and NDK (r28)
- a signing keystore of your own. Its password is read from the environment variable `OPLUS_CAMERA_KS_PASS`.
  Keep the key: Android installs an update only if it is signed with the same one.

```
python3 tools/apk/build_apk.py --dump <dump root> --out out/apk --apktool apktool.jar \
    --sdk <android sdk> --keystore <keystore> --ks-alias <alias>
```

**Without firmware:** `--base <earlier APK>` in place of `--dump` and `--apktool` builds only `src/` and `isp/`
anew and takes everything else from that APK. It takes seconds. With unchanged sources, every file in the result
is identical to the one from the full build. Changes to the other scripts need the full build, and so does an APK from
v0.2-beta or before.

```
python3 tools/apk/build_apk.py --base OplusCam-experimental.apk --out out/apk --sdk <android sdk> \
    --keystore <keystore> --ks-alias <alias>
```

`--no-apk` runs every check without putting the APK together; `--keep-code` reuses the patched app and
SDK of the last run. Tests: `python3 -m unittest discover -s tests`.

On a phone, `tools/apk/device_test.py` takes a photo or video in every mode and checks the files, and
`tools/apk/compare_photos.py` compares photos with the stock camera's.

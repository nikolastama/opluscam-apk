# OplusCam

**The OnePlus 15 camera as one ordinary APK. No root, no module, nothing to flash.**

OnePlus's camera app, its SDK, its processing engine and the engine's models, packed into a single app
called `dev.opluscam.app`. It installs next to the stock camera and needs no other OnePlus package.

**Status: experimental.** It works on a OnePlus 15 with the stock firmware (OxygenOS, Android 17, locked
bootloader). It has not been tried on a custom ROM.

## Requirements

- OnePlus 15 (`infiniti`)
- Android 15 or newer (tested on 17)
- a ROM with OnePlus's own camera driver: OxygenOS, ColorOS, or a custom ROM that uses their camera blobs

## Install

1. Download the APK (about 800 MB) from [Releases](../../releases).
2. Open it on the phone and allow the installation from this source.
3. Open **OplusCam**, grant the permissions, and choose the gallery app that should open your photos. To
   change it later, long-press the app's icon and tap **Gallery app**.

Updates install over the old version only if they are signed with the same key.

## What works

Photo with Ultra HDR, live photos, Portrait, Night, Hi-Res, Master, Text, Tilt-Shift, Panorama, Long
exposure, Dual-view, Video, Pro video, slow motion and time-lapse, with the rear lenses and the front camera.

## Differences from the stock camera

Android keeps some things for the system's own camera, and no app can change that:

- The camera driver develops the photo, not OnePlus's raw processing. Photos in near darkness have more noise.
- Hi-Res is enlarged from 12 megapixels (8 in front). With live photo on, it saves 12 megapixels.
- The video of a live photo isn't stabilised.
- Slow motion runs at 120 frames per second only, and there is no hyperlapse.
- Rear Portrait takes its depth from one lens and blurs the background only behind people.
- Master saves 8-bit photos, with the driver's tones.
- No HDR data in Long exposure, with the flash set to On, and in scenes without bright parts.
- The document scanner tile and the small overview picture at high zoom are left out.

Not tested yet: custom ROMs, the first start after a completely fresh installation, and Portrait with a real
person. Underwater mode was only opened.

## Build

The scripts build the APK from OnePlus's firmware, which you need to supply. See [How it works and how to build it](docs/APK.md).

The shared tools (`tools/*.py`) come from [oplus-camera-los](https://github.com/nikolastama/oplus-camera-los),
the root module for LineageOS.

## License

Scripts, tools and docs: [Apache 2.0](LICENSE). The camera app, libraries and models in the APK belong to
OnePlus/OPPO (ColorOS `CPH2745_17.0.2.301(EX01)`, 11.C.86) and are not part of this repository. This project
is not affiliated with OnePlus or OPPO.

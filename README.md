# OplusCam

**The OnePlus 15 camera as one ordinary APK. No root, no module, nothing to flash.**

OnePlus's camera app, its SDK, its processing engine and the engine's models, packed into a single app
called `dev.opluscam.app`. It installs next to the stock camera and needs no other OnePlus package.

**Status: experimental.** v0.5-beta works on a OnePlus 15 with the stock firmware (ColorOS, Android 17, locked
bootloader) in Photo, Night and Portrait, indoors in dim light; its other modes have not been tried. Night and dim
photos now use OnePlus's Super Night merge. Pictures were blue on LineageOS up to v0.2-beta. That should be fixed, but nobody has confirmed it on
such a phone yet. [What was tested, and how](docs/STATUS.md).

## Requirements

- OnePlus 15 (`infiniti`)
- Android 16 or newer (tested on 17)
- a ROM with OnePlus's own camera driver: OxygenOS, ColorOS, or a custom ROM that uses their camera blobs

## Install

1. Download the APK (about 1.3 GB) from [Releases](../../releases).
2. Open it on the phone and allow the installation from this source.
3. Open **OplusCam**, grant the permissions, and choose the gallery app that should open your photos. To
   change it later, long-press the app's icon and tap **Gallery app**.

If the ROM doesn't have OnePlus's camera driver, the app says so instead of starting. For a bug report, long-press
the icon and tap **Report**: it lists what the driver offers and what went wrong, without photos or personal data.

Updates install over the old version only if they are signed with the same key.

## What works

Photo with Ultra HDR, live photos, Portrait, Night, Hi-Res, Master, Text, Tilt-Shift, Panorama, Long
exposure, Dual-view, Video, Pro video, slow motion and time-lapse, with the rear lenses and the front camera.

## Differences from the stock camera

Android keeps some things for the system's own camera, and no app can change that:

- In Hi-Res, Long exposure, Master and while you hold the shutter button, the camera driver develops the photo,
  not OnePlus's raw processing.
- Scenes with very bright parts can have less detail there at 1x: the stock camera uses a sensor mode with two
  exposures at once.
- Hi-Res is enlarged from 12 megapixels (8 in front). With live photo on, it saves 12 megapixels.
- The video of a live photo isn't stabilised.
- Slow motion runs at 120 frames per second only, not in 720p, and there is no hyperlapse.
- Rear Portrait takes its depth from one lens and blurs the background only behind people.
- Master saves 8-bit photos, with the driver's tones.
- No HDR data in Long exposure.
- The document scanner tile and the small overview picture at high zoom are left out.

Photos from raw frames were matched to the stock camera's indoors, by lamp light and window light. Sunshine was
not compared yet.

Not tested yet: custom ROMs with the present version, and Portrait with a real
person. Underwater mode was only opened.

## Build

The scripts build the APK from OnePlus's firmware, which you need to supply. To change only this project's own
code, an earlier APK is enough. See [How it works and how to build it](docs/APK.md).

The shared tools (`tools/*.py`) come from [oplus-camera-los](https://github.com/nikolastama/oplus-camera-los),
the root module for LineageOS.

## License

Scripts, tools and docs: [Apache 2.0](LICENSE). The camera app, libraries and models in the APK belong to
OnePlus/OPPO (ColorOS `CPH2745_17.0.2.301(EX01)`, 11.C.86) and are not part of this repository. This project
is not affiliated with OnePlus or OPPO.

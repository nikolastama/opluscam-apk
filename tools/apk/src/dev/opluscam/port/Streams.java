package dev.opluscam.port;

import android.graphics.ImageFormat;
import android.hardware.HardwareBuffer;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.params.SessionConfiguration;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.ImageReader;
import android.util.Log;
import android.util.Size;
import com.oplus.ocs.camera.common.surface.SurfaceWrapper;
import com.oplus.ocs.camera.producer.info.CameraCharacteristicsHelper;
import com.oplus.ocs.camera.producer.info.CameraCharacteristicsWrapper;
import com.oplus.ocs.camera.producer.mode.BaseMode;

/** Which of the SDK's streams the camera service gives to an ordinary app. */
public final class Streams {
    /** the camera service replaces a size it doesn't have with the nearest one up to this width */
    private static final int ROUNDED = 1920;

    private static final String PREVIEW = "surface_key_preview";
    private static final int PHOTO_OPERATION = 0x8001;

    private static volatile boolean highSpeed;

    private Streams() {}

    /** a session with this operation is about to get its streams */
    public static void session(int operation) {
        highSpeed = operation == SessionConfiguration.SESSION_HIGH_SPEED;
    }

    /**
     * The reader of an ordinary stream. In a high-speed session (120 frames per second and more)
     * Android allows only the private format, and no reading by the CPU.
     */
    public static ImageReader reader(int width, int height, int format, int images, long usage) {
        if (highSpeed && format == ImageFormat.YUV_420_888) {
            format = ImageFormat.PRIVATE;
            usage &= ~HardwareBuffer.USAGE_CPU_READ_OFTEN;
        }
        return ImageReader.newInstance(width, height, format, images, usage);
    }

    /**
     * One stream that the camera service refuses makes it refuse all of them, and there is no
     * picture. OnePlus's modes ask for some that the driver keeps to itself, such as the 50 MP raw
     * image; the modes work without them.
     */
    public static boolean offered(SurfaceWrapper s) {
        try {
            Size size = s.getHalSurfaceSize();
            int format = s.getFormat();
            if (format <= ImageFormat.PRIVATE) {
                return true;
            }
            if (size == null) {
                Log.i(Port.TAG, "no size known: " + s.getSurfaceUsage() + " of " + s.getCameraType() + ", format " + format);
                return false;
            }
            if (size.getWidth() <= ROUNDED) {
                return true;
            }
            CameraCharacteristicsWrapper c =
                    CameraCharacteristicsHelper.getCameraCharacteristicsWrapper(s.getCameraType());
            StreamConfigurationMap map = c == null ? null : c.getStreamConfigurationMap();
            if (map == null || has(map.getOutputSizes(format), size)
                    || has(map.getHighResolutionOutputSizes(format), size)) {
                return true;
            }
            Log.i(Port.TAG, "not offered by the driver: " + s.getSurfaceUsage() + " of "
                    + s.getCameraType() + ", format " + format + ", " + size);
            return false;
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "streams", e);
            return true;
        }
    }

    /**
     * Hi-Res and the front camera want each pixel of the sensor by itself. An ordinary app gets four of them
     * merged into one, and then the engine enlarges the photo. Unless asked for that size, the camera service
     * would deliver 1920x1440, without a word (see ROUNDED).
     */
    public static void fit(SurfaceWrapper s) {
        try {
            CameraCharacteristicsWrapper c =
                    CameraCharacteristicsHelper.getCameraCharacteristicsWrapper(s.getCameraType());
            Size merged = c == null ? null : c.get().get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE);
            if (merged != null && s.getFormat() == ImageFormat.YUV_420_888
                    && new Size(Dng.BINNING * merged.getWidth(), Dng.BINNING * merged.getHeight())
                            .equals(s.getHalSurfaceSize())) {
                s.setHalSurfaceSize(merged);
            }
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "streams", e);
        }
    }

    /** Hi-Res's preview for live photos in 4K; it asks for 3840x2880, which the driver keeps to itself */
    public static Size livePhotoPreview(String setting) {
        return new Size(4096, 3072);
    }

    /**
     * The operation of the driver for a session. Portrait has its own ones, which work only with
     * private raw streams: without those, the driver's process crashes. The ordinary photo operation
     * serves the same cameras. The engine still knows Portrait by the original number.
     */
    public static int operation(int mode) {
        switch (mode) {
            case 0x8010:
            case 0x8011:
            case 0x8030:
            case 0x8031:
            case 0x8035:
            case 0x8036:
                return PHOTO_OPERATION;
            default:
                return mode;
        }
    }

    /**
     * The reader of a stream with a colour space. For Pro's preview the driver refuses buffers that the
     * GPU may sample, and it crashes on ones with a colour space.
     */
    public static ImageReader reader(ImageReader.Builder builder, SurfaceWrapper s) {
        boolean preview = s.getFormat() == ImageFormat.YCBCR_P010 && PREVIEW.equals(s.getSurfaceUsage());
        if (!preview && s.getFormat() != ImageFormat.YUV_420_888) {
            return builder.build();
        }
        Size size = s.getHalSurfaceSize();
        return new ImageReader.Builder(size.getWidth(), size.getHeight())
                .setMaxImages(s.getMaxImageNumber())
                .setImageFormat(s.getFormat())
                .setUsage(HardwareBuffer.USAGE_CPU_READ_OFTEN | HardwareBuffer.USAGE_GPU_COLOR_OUTPUT)
                .build();
    }

    /**
     * The format of a mode's stream. The driver never delivers full-size 10-bit photos of this kind to an
     * ordinary app, but the same photo in 8 bits. (It does deliver HLG images, see Hdr.java.)
     */
    public static int format(BaseMode mode, String type, String camera, String feature) {
        int format = mode.getSurfaceFormatBySurfaceType(type, camera, feature);
        return format == ImageFormat.YCBCR_P010 && type.startsWith("capture") ? ImageFormat.YUV_420_888 : format;
    }

    private static boolean has(Size[] sizes, Size size) {
        if (sizes != null) {
            for (Size s : sizes) {
                if (s.equals(size)) {
                    return true;
                }
            }
        }
        return false;
    }

    /** Whether a value of an option is in the menus: slow motion has no rate but 120, which 720p lacks. */
    public static boolean offered(String option, String value) {
        switch (option) {
            case "pref_slow_video_rear_fps_v2_key":
                return "120".equals(value);
            case "pref_slow_video_size_key":
                return !"video_size_720p".equals(value);
            default:
                return true;
        }
    }
}

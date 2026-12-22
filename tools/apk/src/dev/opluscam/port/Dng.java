package dev.opluscam.port;

import android.graphics.ImageFormat;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.params.ColorSpaceTransform;
import android.media.Image;
import android.os.ParcelFileDescriptor;
import android.system.ErrnoException;
import android.system.Os;
import android.util.Log;
import com.oplus.ocs.camera.consumer.apsAdapter.adapter.ApsCaptureParam;
import com.oplus.ocs.camera.consumer.apsAdapter.adapter.ApsResult;
import com.oplus.ocs.camera.producer.info.CameraCharacteristicsHelper;
import java.io.File;
import java.io.FileDescriptor;
import java.io.IOException;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Queue;
import java.util.StringTokenizer;
import java.util.concurrent.ConcurrentLinkedQueue;

/**
 * Raw photos.
 *
 * The engine merges the raw frames, crops them to the zoom and writes the DNG file. For that it
 * needs three values that the camera driver adds to a photo for the phone's own camera app only:
 * the crop, and from etc/camera/dng the tone curve and the hue table. This class adds them.
 *
 * It also corrects the colour matrices in the finished file. The engine takes them from the values
 * of the whole rear camera, where the driver has a placeholder, not from those of the lens in use.
 */
public final class Dng {
    /** the rear cameras: focal lengths below this many mm, the zoom at which the whole sensor is used */
    private enum Lens {
        ULTRAWIDE(3f, 0.6f),
        MAIN(9f, 1f),
        TELE(Float.MAX_VALUE, 3.5f);

        final float focalLength;
        final float zoom;

        Lens(float focalLength, float zoom) {
            this.focalLength = focalLength;
            this.zoom = zoom;
        }

        static Lens of(Float focalLength) {
            for (Lens lens : values()) {
                if (focalLength != null && focalLength < lens.focalLength) {
                    return lens;
                }
            }
            return MAIN;
        }
    }

    private static final CaptureResult.Key<float[]> CURVE =
            new CaptureResult.Key<>("android.sensor.profileToneCurve", float[].class);
    private static final CaptureResult.Key<float[]> COLOURS =
            new CaptureResult.Key<>("android.sensor.profileHueSatMap", float[].class);
    private static final CaptureResult.Key<byte[]> CROP =
            new CaptureResult.Key<>("com.qti.cropregions.crop_regions", byte[].class);
    private static final int CURVE_SIZE = 256;
    /** 36 hues, 20 saturations, 20 brightnesses, 3 changes, for each of two kinds of light */
    private static final int COLOURS_SIZE = 36 * 20 * 20 * 3;
    /** crops are in the sensor's own pixels; it joins four of the same colour into one */
    static final int BINNING = 2;

    // TIFF
    private static final int SUB_IFD = 0x14a;
    private static final int FOCAL_LENGTH = 0x920a;
    private static final int SIGNED_FRACTION = 10;
    /** of the numbers in a matrix */
    private static final int FRACTIONS = 9;

    private static final Map<Integer, CameraCharacteristics.Key<ColorSpaceTransform>> MATRICES = Map.of(
            0xc621, CameraCharacteristics.SENSOR_COLOR_TRANSFORM1,
            0xc622, CameraCharacteristics.SENSOR_COLOR_TRANSFORM2,
            0xc623, CameraCharacteristics.SENSOR_CALIBRATION_TRANSFORM1,
            0xc624, CameraCharacteristics.SENSOR_CALIBRATION_TRANSFORM2);

    private static final Map<Lens, CameraCharacteristics> CAMERAS = new EnumMap<>(Lens.class);
    private static final Queue<ParcelFileDescriptor> FILES = new ConcurrentLinkedQueue<>();
    /** photos that wait for the engine; more than these have failed */
    private static final int MAX_FILES = 8;

    private static Lens loaded;
    private static float[] curve;
    private static float[] colours;

    private Dng() {}

    /** a photo's frame and its values, just before the engine gets them */
    public static void frame(ApsCaptureParam frame) {
        try {
            ApsResult.ImageBuffer buffer = frame.getImageBuffer();
            Image image = buffer == null ? null : buffer.getImage();
            if (image != null && image.getFormat() == ImageFormat.RAW_SENSOR) {
                complete(frame.getLogicMeta(), image);
                if (frame.getPhysicMeta() != frame.getLogicMeta()) {
                    complete(frame.getPhysicMeta(), image);
                }
            }
        } catch (ReflectiveOperationException | IOException | RuntimeException e) {
            Log.w(Port.TAG, "raw photo without its crop and colour profile", e);
        }
    }

    private static synchronized void complete(CameraMetadata values, Image image)
            throws ReflectiveOperationException, IOException {
        if (!(values instanceof CaptureResult)) {
            return;
        }
        CaptureResult result = (CaptureResult) values;
        Lens lens = Lens.of(result.get(CaptureResult.LENS_FOCAL_LENGTH));
        Object data = CaptureResult.class.getMethod("getNativeMetadata").invoke(result);
        Method set = data.getClass().getMethod("set", CaptureResult.Key.class, Object.class);
        if (result.get(CROP) == null) {
            Float zoom = result.get(CaptureResult.CONTROL_ZOOM_RATIO);
            set.invoke(data, CROP, crop(image.getWidth(), image.getHeight(), zoom == null ? 1 : zoom / lens.zoom));
        }
        String id = result.get(CaptureResult.LOGICAL_MULTI_CAMERA_ACTIVE_PHYSICAL_ID);
        if (id != null && !CAMERAS.containsKey(lens)) {
            CAMERAS.put(lens, CameraCharacteristicsHelper.getCameraInfo(Integer.parseInt(id)));
        }
        float[] now = result.get(CURVE);
        if (now == null || now.length != CURVE_SIZE) {
            load(lens);
            set.invoke(data, CURVE, curve);
            set.invoke(data, COLOURS, colours);
        }
    }

    /** four rectangles (left, top, width, height); the engine uses the second and the last, the whole sensor */
    static byte[] crop(int width, int height, float zoom) {
        int w = width * BINNING;
        int h = height * BINNING;
        int cropWidth = Math.min(w, Math.round(w / zoom));
        int cropHeight = Math.min(h, Math.round(h / zoom));
        int[] crop = {(w - cropWidth) / 2, (h - cropHeight) / 2, cropWidth, cropHeight};
        int[] whole = {0, 0, w, h};
        ByteBuffer out = ByteBuffer.allocate(4 * 4 * Integer.BYTES).order(ByteOrder.nativeOrder());
        out.asIntBuffer().put(crop).put(crop).put(crop).put(whole);
        return out.array();
    }

    private static void load(Lens lens) throws IOException {
        if (lens == loaded) {
            return;
        }
        String name = "_infiniti" + lens.name().toLowerCase(Locale.ROOT) + ".txt";
        float[] c = new float[CURVE_SIZE];
        float[] h = new float[2 * COLOURS_SIZE];
        read("ToneCurve" + name, c, 0, CURVE_SIZE);
        read("D28HUESATMap" + name, h, 0, COLOURS_SIZE);
        read("D65HUESATMap" + name, h, COLOURS_SIZE, COLOURS_SIZE);
        curve = c;
        colours = h;
        loaded = lens;
    }

    private static void read(String name, float[] to, int from, int count) throws IOException {
        File file = Port.file("etc/camera/dng/" + name);
        StringTokenizer numbers = new StringTokenizer(new String(Files.readAllBytes(file.toPath())), ", \t\r\n");
        if (numbers.countTokens() != count) {
            throw new IOException(file + " has " + numbers.countTokens() + " numbers, not " + count);
        }
        for (int i = 0; i < count; i++) {
            to[from + i] = Float.parseFloat(numbers.nextToken());
        }
    }

    /** a photo's settings (name, value, name, value ...), just before the engine starts to work on it */
    public static void photo(String[] settings) {
        int i = settings == null ? -1 : Arrays.asList(settings).indexOf("dng_fd");
        if (i < 0 || i + 1 == settings.length) {
            return;
        }
        try {
            FILES.add(ParcelFileDescriptor.fromFd(Integer.parseInt(settings[i + 1])));
            if (FILES.size() > MAX_FILES) {
                FILES.remove().close();
            }
        } catch (IOException | RuntimeException e) {
            Log.w(Port.TAG, "raw photo keeps its placeholder colours", e);
        }
    }

    /** the engine has written another file */
    public static void written() {
        for (ParcelFileDescriptor file : FILES) {
            if (file.getStatSize() > 0 && FILES.remove(file)) {
                try (file) {
                    matrices(file.getFileDescriptor());
                } catch (ErrnoException | IOException | RuntimeException e) {
                    Log.w(Port.TAG, "raw photo keeps its placeholder colours", e);
                }
            }
        }
    }

    private static synchronized void matrices(FileDescriptor file) throws ErrnoException, IOException {
        ByteBuffer head = read(file, 0, 8);
        if (head.getShort(0) != 0x4949) {
            throw new IOException("not a little-endian TIFF file");
        }
        Map<Integer, Integer> main = values(file, head.getInt(4));
        ByteBuffer focalLength = read(file, main.get(FOCAL_LENGTH), 8);
        CameraCharacteristics camera = CAMERAS.get(Lens.of((float) focalLength.getInt(0) / focalLength.getInt(4)));
        if (camera == null) {
            return;
        }
        for (Map<Integer, Integer> part : List.of(main, values(file, main.get(SUB_IFD)))) {
            for (Map.Entry<Integer, CameraCharacteristics.Key<ColorSpaceTransform>> tag : MATRICES.entrySet()) {
                ColorSpaceTransform matrix = camera.get(tag.getValue());
                Integer at = part.get(tag.getKey());
                if (matrix != null && at != null) {
                    int[] fractions = new int[2 * FRACTIONS];
                    matrix.copyElements(fractions, 0);
                    ByteBuffer out = ByteBuffer.allocate(8 * FRACTIONS).order(ByteOrder.LITTLE_ENDIAN);
                    out.asIntBuffer().put(fractions);
                    Os.pwrite(file, out, at);
                }
            }
        }
    }

    /** where a TIFF directory has the value of each tag; matrices only if they are 9 signed fractions */
    private static Map<Integer, Integer> values(FileDescriptor file, int directory) throws ErrnoException, IOException {
        int count = read(file, directory, 2).getShort(0) & 0xffff;
        ByteBuffer tags = read(file, directory + 2, 12 * count);
        Map<Integer, Integer> values = new HashMap<>();
        for (int at = 0; at < tags.limit(); at += 12) {
            int tag = tags.getShort(at) & 0xffff;
            if (!MATRICES.containsKey(tag) || tags.getShort(at + 2) == SIGNED_FRACTION && tags.getInt(at + 4) == FRACTIONS) {
                values.put(tag, tags.getInt(at + 8));
            }
        }
        return values;
    }

    private static ByteBuffer read(FileDescriptor file, long at, int count) throws ErrnoException, IOException {
        ByteBuffer bytes = ByteBuffer.allocate(count).order(ByteOrder.LITTLE_ENDIAN);
        while (bytes.hasRemaining()) {
            if (Os.pread(file, bytes, at + bytes.position()) <= 0) {
                throw new IOException("the file is too short");
            }
        }
        return bytes;
    }
}

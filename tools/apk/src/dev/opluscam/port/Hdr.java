package dev.opluscam.port;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.ImageFormat;
import android.hardware.HardwareBuffer;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.DynamicRangeProfiles;
import android.hardware.camera2.params.OutputConfiguration;
import android.hardware.camera2.params.SessionConfiguration;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.Log;
import android.util.Size;
import android.view.Surface;
import com.oplus.camera.jni.FormatConverter;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.ShortBuffer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * HDR photos: a gain map (Ultra HDR) tells an HDR screen where a photo should shine, in the file layout of the
 * stock camera. A screen or app without HDR shows the photo as before. There are two ways to it.
 *
 * Photos from raw frames: OnePlus's camera makes the map from the light in the scene, compared with the
 * brightest spot. The same is done here, from the finished photo.
 *
 * Photos that the driver develops: it gives every app 10-bit HLG images. So the camera takes a small one
 * through the same lens right before each photo. Where it is brighter than the finished photo, the photo has
 * lost highlights: the difference is the gain map.
 */
public final class Hdr {
    private static final Size FRAME = new Size(1920, 1440);
    /** one value for so many pixels of the frame in each direction */
    private static final int STEP = 2;
    private static final int COLUMNS = FRAME.getWidth() / STEP;
    private static final int ROWS = FRAME.getHeight() / STEP;
    private static final int LARGE_PHOTO = 7_500_000;
    /** OnePlus's number for the sessions of MASTER: there the driver hangs after a photo with an HLG image */
    private static final int MASTER_SESSION = 0x8009;
    private static final int FRAMES_KEPT = 8;
    /** nanoseconds between a photo and its frame */
    private static final long SAME_MOMENT = 700_000_000;

    /** size of the small pictures that tell how the photo lies in the frame */
    private static final int GRID = 32;
    private static final int FINE_GRID = 64;
    /** 1 for the same picture; below this the frame shows something else than the photo */
    private static final double SAME = 0.9;
    /** below this the picture may be the same, but not everything is in the same place */
    private static final double SAME_PLACE = 0.985;

    /** the gain map is smoothed over so many pixels to each side */
    private static final int RADIUS = 4;
    /** log2 of the brightest gain */
    private static final float LIMIT = 3;
    /** log2 of how much brighter the driver makes the ordinary tones in HLG */
    private static final float USUAL_OFFSET = 0.44f;

    /** log2 of the brightness of an 8-bit value (sRGB) and of a 10-bit one (HLG), 0 is white on paper */
    private static final float[] SDR = new float[256];
    private static final float[] HLG = new float[1024];

    static {
        for (int i = 0; i < SDR.length; i++) {
            double v = i / 255.0;
            SDR[i] = log2(v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4));
        }
        for (int i = 0; i < HLG.length; i++) {
            double v = Math.min(1, Math.max(0, (i - 64) / 876.0));
            HLG[i] = log2((v <= 0.5 ? v * v / 3 : (Math.exp((v - 0.55991073) / 0.17883277) + 0.28466892) / 12) / 0.2646);
        }
    }

    /** the last frames by their time; also the lock for the next field */
    private static final Map<Long, short[]> frames = new LinkedHashMap<>();
    /** until then a frame may still come (SystemClock.elapsedRealtime) */
    private static long expectedUntil;
    private static Handler worker;
    private static List<ImageReader> readers = new ArrayList<>();
    private static List<ImageReader> previous = new ArrayList<>();
    /** for each photo stream of the present session, the one for its HLG images */
    private static volatile Map<Surface, Surface> targets = Map.of();

    private Hdr() {}

    private static float log2(double v) {
        return (float) (Math.log(Math.max(v, 1e-6)) / Math.log(2));
    }

    // ---- the camera

    /** instead of the camera's own call: the session gets one more stream if it is one for photos */
    public static void createSession(CameraDevice camera, SessionConfiguration wanted) throws CameraAccessException {
        targets = Map.of();
        try {
            if (hasRaw(wanted)) {
                camera.createCaptureSession(wanted);
                return;
            }
            Map<Surface, OutputConfiguration> photos = photos(wanted);
            if (wanted.getSessionType() != SessionConfiguration.SESSION_HIGH_SPEED
                    && wanted.getSessionType() != MASTER_SESSION && !photos.isEmpty()) {
                camera.createCaptureSession(withFrames(camera, wanted, photos));
                return;
            }
        } catch (CameraAccessException e) {
            throw e;
        } catch (Exception e) {
            Log.w(Port.TAG, "no HDR photos in this session", e);
            targets = Map.of();
        }
        camera.createCaptureSession(wanted);
    }

    static int format(Surface s) throws ReflectiveOperationException {
        return (int) Class.forName("android.hardware.camera2.utils.SurfaceUtils")
                .getMethod("getSurfaceFormat", Surface.class).invoke(null, s);
    }

    private static boolean hasRaw(SessionConfiguration session) throws ReflectiveOperationException {
        for (OutputConfiguration output : session.getOutputConfigurations()) {
            Surface s = output.getSurface();
            if (s != null && (format(s) == ImageFormat.RAW10 || format(s) == ImageFormat.RAW_SENSOR)) {
                return true;
            }
        }
        return false;
    }

    /** the streams of large 4:3 images, one for each lens */
    private static Map<Surface, OutputConfiguration> photos(SessionConfiguration session) throws ReflectiveOperationException {
        Class<?> utils = Class.forName("android.hardware.camera2.utils.SurfaceUtils");
        Map<Surface, OutputConfiguration> photos = new LinkedHashMap<>();
        for (OutputConfiguration output : session.getOutputConfigurations()) {
            Surface s = output.getSurface();
            if (s != null && format(s) == ImageFormat.YUV_420_888) {
                Size size = (Size) utils.getMethod("getSurfaceSize", Surface.class).invoke(null, s);
                // the front camera's are 3280 x 2464
                if (size.getWidth() * size.getHeight() > LARGE_PHOTO
                        && Math.abs(size.getWidth() * 3 - size.getHeight() * 4) < size.getHeight() / 20) {
                    photos.put(s, output);
                }
            }
        }
        return photos;
    }

    private static SessionConfiguration withFrames(CameraDevice camera, SessionConfiguration wanted,
            Map<Surface, OutputConfiguration> photos) throws ReflectiveOperationException {
        if (worker == null) {
            HandlerThread thread = new HandlerThread("hdr");
            thread.start();
            worker = new Handler(thread.getLooper());
        }
        // the ones before may still be in use by a session that is closing
        previous.forEach(ImageReader::close);
        previous = readers;
        readers = new ArrayList<>();
        List<OutputConfiguration> outputs = new ArrayList<>(wanted.getOutputConfigurations());
        Map<Surface, Surface> pairs = new HashMap<>();
        // One stream for each lens, so that both images are straightened and cut in the same way. Not one for
        // each photo stream: the front camera has two of those, and with two HLG streams its driver hangs.
        Map<String, Surface> lenses = new HashMap<>();
        for (Map.Entry<Surface, OutputConfiguration> photo : photos.entrySet()) {
            String lens = (String) OutputConfiguration.class.getMethod("getPhysicalCameraId").invoke(photo.getValue());
            if (lenses.containsKey(lens)) {
                pairs.put(photo.getKey(), lenses.get(lens));
                continue;
            }
            ImageReader reader = ImageReader.newInstance(FRAME.getWidth(), FRAME.getHeight(), ImageFormat.YCBCR_P010, 3,
                    HardwareBuffer.USAGE_CPU_READ_OFTEN);
            reader.setOnImageAvailableListener(Hdr::keep, worker);
            readers.add(reader);
            OutputConfiguration output = new OutputConfiguration(reader.getSurface());
            output.setDynamicRangeProfile(DynamicRangeProfiles.HLG10);
            if (lens != null) {
                output.setPhysicalCameraId(lens);
            }
            outputs.add(output);
            lenses.put(lens, reader.getSurface());
            pairs.put(photo.getKey(), reader.getSurface());
        }
        CameraCaptureSession.StateCallback callback = wanted.getStateCallback();
        SessionConfiguration more = new SessionConfiguration(wanted.getSessionType(), outputs, wanted.getExecutor(),
                new CameraCaptureSession.StateCallback() {
                    @Override
                    public void onConfigureFailed(CameraCaptureSession session) {
                        Log.w(Port.TAG, "the driver refuses HDR photos in this session");
                        targets = Map.of();
                        try {
                            camera.createCaptureSession(wanted);
                        } catch (CameraAccessException | RuntimeException e) {
                            callback.onConfigureFailed(session);
                        }
                    }

                    @Override public void onConfigured(CameraCaptureSession s) { callback.onConfigured(s); }
                    @Override public void onReady(CameraCaptureSession s) { callback.onReady(s); }
                    @Override public void onActive(CameraCaptureSession s) { callback.onActive(s); }
                    @Override public void onClosed(CameraCaptureSession s) { callback.onClosed(s); }
                    @Override public void onCaptureQueueEmpty(CameraCaptureSession s) { callback.onCaptureQueueEmpty(s); }
                    @Override public void onSurfacePrepared(CameraCaptureSession s, Surface p) { callback.onSurfacePrepared(s, p); }
                });
        if (wanted.getInputConfiguration() != null) {
            more.setInputConfiguration(wanted.getInputConfiguration());
        }
        more.setSessionParameters(wanted.getSessionParameters());
        targets = pairs;
        return more;
    }

    /**
     * Takes the HLG image and then the photos of the same lens. Not both with one request: then the driver
     * would take the photo from one frame only, without merging several against noise. And not the photo
     * first: the merged frames would lie between the two, up to 0.6 s in which things move.
     */
    public static int captureBurst(CameraCaptureSession session, List<CaptureRequest> photos,
            CameraCaptureSession.CaptureCallback callback, Handler handler) throws CameraAccessException {
        Raw.sent(photos);
        try {
            CaptureRequest photo = photos.get(0);
            Surface target = null;
            for (Object s : (Collection<?>) CaptureRequest.class.getMethod("getTargets").invoke(photo)) {
                target = targets.getOrDefault(s, target);
            }
            Integer light = photo.get(CaptureRequest.CONTROL_AE_MODE);
            boolean flash = light != null && (light == CaptureRequest.CONTROL_AE_MODE_ON_ALWAYS_FLASH
                    || light == CaptureRequest.CONTROL_AE_MODE_ON_AUTO_FLASH_REDEYE);
            if (target != null && !flash && expect()) {
                CaptureRequest.Builder frame = session.getDevice().createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                for (CaptureRequest.Key<?> key : photo.getKeys()) {
                    copy(photo, frame, key);
                }
                if (light != null && light == CaptureRequest.CONTROL_AE_MODE_ON_AUTO_FLASH) {
                    frame.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON);
                }
                frame.addTarget(target);
                session.capture(frame.build(), null, null);
            }
        } catch (CameraAccessException | ReflectiveOperationException | RuntimeException e) {
            Log.w(Port.TAG, "no HDR frame for this photo", e);
        }
        return session.captureBurst(photos, callback, handler);
    }

    private static <T> void copy(CaptureRequest from, CaptureRequest.Builder to, CaptureRequest.Key<T> key) {
        String name = key.getName();
        if (name.endsWith(".enableMFNR") || name.equals("android.control.enableZsl")) {
            return; // one frame, taken now
        }
        try {
            to.set(key, from.get(key));
        } catch (RuntimeException e) {
            // a setting that this template doesn't have
        }
    }

    /** notes that a frame is on its way; false if there is one already, as in a fast series */
    private static boolean expect() {
        synchronized (frames) {
            long now = SystemClock.elapsedRealtime();
            if (now < expectedUntil) {
                return false;
            }
            expectedUntil = now + 1500;
            return true;
        }
    }

    /** the frame for a photo that was started at this time, or null */
    private static short[] frame(long time) {
        synchronized (frames) {
            while (true) {
                long nearest = Long.MAX_VALUE;
                for (long t : frames.keySet()) {
                    if (Math.abs(t - time) < Math.abs(nearest - time)) {
                        nearest = t;
                    }
                }
                if (Math.abs(nearest - time) < SAME_MOMENT) {
                    return frames.get(nearest);
                }
                long wait = expectedUntil - SystemClock.elapsedRealtime();
                if (wait <= 0) {
                    return null;
                }
                try {
                    frames.wait(wait);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return null;
                }
            }
        }
    }

    private static void keep(ImageReader from) {
        try (Image image = from.acquireNextImage()) {
            if (image == null) {
                return;
            }
            Image.Plane plane = image.getPlanes()[0];
            ShortBuffer all = plane.getBuffer().order(ByteOrder.LITTLE_ENDIAN).asShortBuffer();
            int stride = plane.getRowStride() / 2;
            short[] row = new short[FRAME.getWidth()];
            int[] sums = new int[COLUMNS];
            short[] out = new short[COLUMNS * ROWS];
            for (int y = 0; y < ROWS; y++) {
                Arrays.fill(sums, 0);
                for (int i = 0; i < STEP; i++) {
                    all.position((y * STEP + i) * stride);
                    all.get(row);
                    for (int x = 0; x < COLUMNS * STEP; x++) {
                        sums[x / STEP] += (row[x] & 0xffff) >> 6;
                    }
                }
                for (int x = 0; x < COLUMNS; x++) {
                    out[y * COLUMNS + x] = (short) (sums[x] / (STEP * STEP));
                }
            }
            synchronized (frames) {
                frames.put(image.getTimestamp(), out);
                if (frames.size() > FRAMES_KEPT) {
                    frames.remove(frames.keySet().iterator().next());
                }
                expectedUntil = 0;
                frames.notifyAll();
            }
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "HDR frame", e);
        }
    }

    // ---- the photo

    /**
     * A photo that is about to be saved: the same file with a gain map, or null to save it as it is.
     *
     * @param data the file, or null if it is in the buffer
     * @param time when the photo was taken, by the clock of the camera
     */
    public static byte[] photo(byte[] data, HardwareBuffer buffer, long size, long time, String format) {
        if (Raw.made(time) || targets.isEmpty() || !"jpeg".equalsIgnoreCase(format)) {
            return null;
        }
        short[] frame = frame(time);
        return frame == null ? null : withMap(data, buffer, size, frame);
    }

    /** the photo with a gain map, from the frame or from the photo itself; null if it can't have one */
    private static byte[] withMap(byte[] data, HardwareBuffer buffer, long size, short[] frame) {
        try {
            if (data == null && buffer != null && !buffer.isClosed()) {
                data = FormatConverter.getDataFromHardwareBuffer(buffer, size);
            }
            if (data == null || data.length < 4 || (data[0] & 0xff) != 0xff || (data[1] & 0xff) != 0xd8) {
                return null;
            }
            BitmapFactory.Options options = new BitmapFactory.Options();
            options.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(data, 0, data.length, options);
            // To about the size of the frame: 1024 for a photo of 4096, 820 for one of 6560. Without a frame twice
            // that: the stock camera's maps have half as many rows and columns as the photo.
            int least = frame == null ? 1100 : 550;
            options.inSampleSize = Math.max(1, Integer.highestOneBit(Math.max(options.outWidth, options.outHeight) / least));
            options.inJustDecodeBounds = false;
            Bitmap photo = BitmapFactory.decodeByteArray(data, 0, data.length, options);
            int width = photo.getWidth();
            int height = photo.getHeight();
            int[] pixels = new int[width * height];
            photo.getPixels(pixels, 0, width, 0, 0, width, height);
            for (int i = 0; i < pixels.length; i++) {
                int p = pixels[i];
                pixels[i] = ((p >> 16 & 255) * 54 + (p >> 8 & 255) * 183 + (p & 255) * 19) >> 8;
            }
            float most;
            if (frame == null) {
                data = Extras.without(data, "local.hdr.");
                most = scene(pixels);
            } else {
                int[] position = position(pixels, width, height, frame);
                if (position == null) {
                    return null;
                }
                most = gain(pixels, position, frame, width);
            }
            for (int i = 0; i < pixels.length; i++) {
                pixels[i] = 0xff000000 | pixels[i] * 0x10101;
            }
            photo = Bitmap.createBitmap(pixels, width, height, Bitmap.Config.ARGB_8888);
            ByteArrayOutputStream map = new ByteArrayOutputStream(1 << 18);
            photo.compress(Bitmap.CompressFormat.JPEG, 90, map);
            return join(data, map.toByteArray(), most);
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "HDR photo", e);
            return null;
        }
    }

    /** any photo that is about to be written: with a gain map if it was made from raw frames */
    public static byte[] raw(byte[] data, HardwareBuffer buffer, long size, long time) {
        byte[] more = Raw.made(time) ? withMap(data, buffer, size, null) : null;
        return more == null ? data : more;
    }

    /** how long the photo from raw() is */
    public static long size(byte[] data, HardwareBuffer buffer, long size) {
        return data == null ? size : data.length;
    }

    /** log2 of the brightest gain in a photo from raw frames */
    private static final float SCENE_LIMIT = 2;
    private static final double SCENE_GAIN = 1.6;
    private static final double SCENE_CURVE = 0.32;
    /** this part of the photo is as bright as the brightest spot or less */
    private static final double SCENE_BRIGHTEST = 0.98;
    /** level of the finished photo -> level before the curve in isp/develop.cpp, which takes off the highlights */
    private static final int[][] LEVELS = {{0, 0}, {11, 8}, {21, 16}, {30, 24}, {42, 34}, {61, 46}, {82, 58}, {105, 72},
            {126, 88}, {149, 104}, {168, 122}, {183, 142}, {197, 165}, {210, 190}, {224, 215}, {240, 238}, {255, 255}};

    /** brightness of each pixel -> its gain, 255 is the limit; returns the limit */
    private static float scene(int[] pixels) {
        double[] light = new double[256];
        for (int i = 0, k = 0; i < 256; i++) {
            while (i > LEVELS[k + 1][0]) {
                k++;
            }
            double part = (i - LEVELS[k][0]) / (double) (LEVELS[k + 1][0] - LEVELS[k][0]);
            double v = (LEVELS[k][1] + part * (LEVELS[k + 1][1] - LEVELS[k][1])) / 255;
            light[i] = v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
        }
        int[] count = new int[256];
        for (int p : pixels) {
            count[p]++;
        }
        int brightest = 0;
        for (int all = count[0]; all < pixels.length * SCENE_BRIGHTEST && brightest < 255; all += count[brightest]) {
            brightest++;
        }
        int[] gains = new int[256];
        for (int i = 0; i < 256; i++) {
            double gain = SCENE_GAIN * Math.pow(light[i] / Math.max(light[brightest], 1e-3), SCENE_CURVE);
            gains[i] = (int) Math.round(255 * Math.min(1, gain / SCENE_LIMIT));
        }
        for (int i = 0; i < pixels.length; i++) {
            pixels[i] = gains[pixels[i]];
        }
        return SCENE_LIMIT;
    }

    /** how the photo lies in the frame */
    private static final class Position {
        final int width;
        final int height;
        /** the photo is turned by 90 degrees, and its axes run the other way */
        final boolean upright;
        final boolean left;
        final boolean up;
        final double scale;
        /** what the engine did after the driver: size, straightened lens, shift in columns and rows */
        final double[] change = {1, 0, 0, 0};

        Position(int width, int height, int turn) {
            this.width = width;
            this.height = height;
            upright = (turn & 1) != 0;
            left = (turn & 2) != 0;
            up = (turn & 4) != 0;
            // the largest part of the frame with the photo's shape
            scale = Math.min(COLUMNS / (double) (upright ? height : width), ROWS / (double) (upright ? width : height));
        }

        /** the place in the frame for a pixel of the photo */
        int of(int x, int y) {
            double h = (upright ? y - (height - 1) / 2.0 : x - (width - 1) / 2.0) * scale;
            double v = (upright ? x - (width - 1) / 2.0 : y - (height - 1) / 2.0) * scale;
            // 0.9 is the mean over the picture: so a change of the lens doesn't change the size as well
            double size = change[0] * (1 + change[1] * ((h * h + v * v) * 4 / (ROWS * ROWS) - 0.9));
            int column = (int) Math.round((COLUMNS - 1) / 2.0 + (left ? -h : h) * size + change[2]);
            int row = (int) Math.round((ROWS - 1) / 2.0 + (up ? -v : v) * size + change[3]);
            return Math.min(ROWS - 1, Math.max(0, row)) * COLUMNS + Math.min(COLUMNS - 1, Math.max(0, column));
        }
    }

    /**
     * Where each pixel of the photo is in the frame, or null if the frame doesn't fit. The photo may be
     * turned, mirrored and cut to another shape; comparing the pictures shows how.
     */
    private static int[] position(int[] photo, int width, int height, short[] frame) {
        Likeness coarse = new Likeness(photo, width, height, frame, GRID);
        double best = 0;
        Position found = null;
        for (int turn = 0; turn < 8; turn++) {
            Position p = new Position(width, height, turn);
            if (width != height && p.upright != height > width) {
                continue;
            }
            double same = coarse.of(p);
            if (same > best) {
                best = same;
                found = p;
            }
        }
        if (found == null) {
            return null;
        }
        // The engine straightens the pictures of the ultrawide lens a little more than the driver, and
        // the usual view of the front camera is a part of its picture.
        Likeness fine = new Likeness(photo, width, height, frame, FINE_GRID);
        if (fine.of(found) < SAME_PLACE) {
            fit(coarse, found, new double[] {0.04, 0.02, 6, 6}, 4);
            fit(fine, found, new double[] {0.004, 0.004, 1.5, 1.5}, 3);
            best = coarse.of(found);
        }
        Log.i(Port.TAG, "HDR photo " + width + "x" + height + ", likeness " + best + ", " + Arrays.toString(found.change));
        if (best < SAME) {
            return null;
        }
        int[] out = new int[photo.length];
        for (int y = 0; y < height; y++) {
            for (int x = 0; x < width; x++) {
                out[y * width + x] = found.of(x, y);
            }
        }
        return out;
    }

    /** changes one value after the other as long as the pictures get more alike, then in smaller steps */
    private static void fit(Likeness likeness, Position p, double[] steps, int halvings) {
        double best = likeness.of(p);
        while (halvings >= 0) {
            boolean better = false;
            for (int i = 0; i < steps.length; i++) {
                double before = p.change[i];
                double chosen = before;
                for (int sign = -1; sign <= 1; sign += 2) {
                    p.change[i] = before + sign * steps[i];
                    double same = likeness.of(p);
                    if (same > best) {
                        best = same;
                        chosen = p.change[i];
                        better = true;
                    }
                }
                p.change[i] = chosen;
            }
            if (!better) {
                halvings--;
                for (int i = 0; i < steps.length; i++) {
                    steps[i] /= 2;
                }
            }
        }
    }

    /** compares the photo and the frame by the mean values in the cells of a grid */
    private static final class Likeness {
        private final short[] frame;
        private final int grid;
        /** the points that are looked at: place in the photo and cell */
        private final int[] x;
        private final int[] y;
        private final int[] cell;
        private final int[] points;
        /** the photo's part: difference of each cell from the mean, and the sum of the squares */
        private final double[] photo;
        private double squares = 1e-9;

        Likeness(int[] pixels, int width, int height, short[] frame, int grid) {
            this.frame = frame;
            this.grid = grid;
            int step = Math.max(1, width / (grid * 3));
            int columns = (width - step / 2 + step - 1) / step;
            int rows = (height - step / 2 + step - 1) / step;
            x = new int[columns * rows];
            y = new int[x.length];
            cell = new int[x.length];
            points = new int[grid * grid];
            photo = new double[grid * grid];
            for (int i = 0; i < x.length; i++) {
                x[i] = step / 2 + i % columns * step;
                y[i] = step / 2 + i / columns * step;
                cell[i] = y[i] * grid / height * grid + x[i] * grid / width;
                points[cell[i]]++;
                photo[cell[i]] += pixels[y[i] * width + x[i]];
            }
            squares += center(photo);
        }

        /** the correlation: 1 if both show the same */
        double of(Position position) {
            double[] other = new double[grid * grid];
            for (int i = 0; i < x.length; i++) {
                other[cell[i]] += frame[position.of(x[i], y[i])];
            }
            double otherSquares = 1e-9 + center(other);
            double both = 0;
            for (int i = 0; i < other.length; i++) {
                both += photo[i] * other[i];
            }
            return both / Math.sqrt(squares * otherSquares);
        }

        /** turns sums into differences from the mean, and returns the sum of their squares */
        private double center(double[] cells) {
            double sum = 0;
            for (int i = 0; i < cells.length; i++) {
                sum += cells[i] /= Math.max(1, points[i]);
            }
            double squares = 0;
            for (int i = 0; i < cells.length; i++) {
                cells[i] -= sum / cells.length;
                squares += cells[i] * cells[i];
            }
            return squares;
        }
    }

    /** turns the photo's brightness into the gain map (0 to 255) and returns log2 of the gain for 255 */
    private static float gain(int[] photo, int[] position, short[] frame, int width) {
        // In ordinary tones both pictures differ by a constant factor. Only what goes beyond it is lost light.
        int[] histogram = new int[400];
        int count = 0;
        for (int i = 0; i < photo.length; i++) {
            if (photo[i] >= 70 && photo[i] <= 150) {
                float d = HLG[frame[position[i]]] - SDR[photo[i]];
                histogram[Math.min(399, Math.max(0, Math.round((d + 2) * 100)))]++;
                count++;
            }
        }
        float offset = USUAL_OFFSET;
        if (count > photo.length / 200) {
            int i = 0;
            for (int seen = 0; seen < count / 2; i++) {
                seen += histogram[i];
            }
            offset = i / 100f - 2;
        }
        float[] gain = new float[photo.length];
        for (int i = 0; i < photo.length; i++) {
            gain[i] = Math.min(LIMIT, Math.max(0, HLG[frame[position[i]]] - SDR[photo[i]] - offset));
            // Lost highlights are bright in the photo. Gain in darker places is noise, or something moved
            // between the photo and the frame.
            gain[i] = Math.min(gain[i], Math.max(0, photo[i] - 60) / 60f);
        }
        smooth(gain, photo, width);
        float most = 0.5f;
        for (float g : gain) {
            most = Math.max(most, g);
        }
        for (int i = 0; i < photo.length; i++) {
            photo[i] = Math.min(255, Math.max(0, Math.round(gain[i] / most * 255)));
        }
        return most;
    }

    /**
     * Takes the noise of the small frame out of the gain. Around each pixel the gain becomes a straight
     * function of the photo's brightness, so the edges of the photo stay sharp (a guided filter).
     */
    private static void smooth(float[] gain, int[] photo, int width) {
        int n = gain.length;
        float[] light = new float[n];
        float[] square = new float[n];
        float[] product = new float[n];
        for (int i = 0; i < n; i++) {
            light[i] = photo[i] / 255f;
            square[i] = light[i] * light[i];
            product[i] = light[i] * gain[i];
        }
        float[] meanLight = light.clone();
        mean(meanLight, width);
        mean(square, width);
        mean(product, width);
        mean(gain, width);
        for (int i = 0; i < n; i++) {
            float slope = (product[i] - meanLight[i] * gain[i]) / (square[i] - meanLight[i] * meanLight[i] + 0.001f);
            product[i] = slope;
            square[i] = gain[i] - slope * meanLight[i];
        }
        mean(product, width);
        mean(square, width);
        for (int i = 0; i < n; i++) {
            gain[i] = product[i] * light[i] + square[i];
        }
    }

    /** replaces each value by the mean of the square around it */
    private static void mean(float[] values, int width) {
        int height = values.length / width;
        for (int y = 0; y < height; y++) {
            mean(values, y * width, 1, width);
        }
        for (int x = 0; x < width; x++) {
            mean(values, x, width, height);
        }
    }

    private static void mean(float[] values, int start, int step, int count) {
        float[] last = new float[RADIUS + 1];
        double sum = 0;
        int used = 0;
        for (int i = 0; i < RADIUS && i < count; i++) {
            sum += values[start + i * step];
            used++;
        }
        for (int i = 0; i < count; i++) {
            if (i + RADIUS < count) {
                sum += values[start + (i + RADIUS) * step];
                used++;
            }
            if (i > RADIUS) {
                // this one has already been replaced
                sum -= last[(i - RADIUS - 1) % last.length];
                used--;
            }
            last[i % last.length] = values[start + i * step];
            values[start + i * step] = (float) (sum / used);
        }
    }

    // ---- the file

    private static final String XMP = "http://ns.adobe.com/xap/1.0/\0";
    private static final String XMP_START = "<x:xmpmeta xmlns:x=\"adobe:ns:meta/\" x:xmptk=\"Adobe XMP Core 5.1.2\">"
            + "<rdf:RDF xmlns:rdf=\"http://www.w3.org/1999/02/22-rdf-syntax-ns#\"><rdf:Description"
            + " xmlns:hdrgm=\"http://ns.adobe.com/hdr-gain-map/1.0/\" hdrgm:Version=\"1.0\"";
    private static final String XMP_END = "</rdf:RDF></x:xmpmeta>";

    /** photo, gain map, and what OnePlus writes after the photo: the galleries look for that at the end */
    private static byte[] join(byte[] photo, byte[] map, float most) {
        // after the first segments, JFIF and Exif
        int head = 2;
        while ((photo[head] & 0xff) == 0xff && ((photo[head + 1] & 0xff) == 0xe0 || (photo[head + 1] & 0xff) == 0xe1)) {
            if (new String(photo, head + 4, XMP.length(), StandardCharsets.ISO_8859_1).equals(XMP)) {
                return null; // something else is packed into this file, such as a live photo
            }
            head += 2 + length(photo, head);
        }
        int end = head;
        while ((photo[end + 1] & 0xff) != 0xda) {
            end += 2 + length(photo, end);
        }
        while ((photo[end] & 0xff) != 0xff || (photo[end + 1] & 0xff) != 0xd9) {
            end++;
        }
        end += 2;

        byte[] mapInfo = segment(0xe1, (XMP + XMP_START + " hdrgm:GainMapMin=\"0\" hdrgm:GainMapMax=\"" + most
                + "\" hdrgm:Gamma=\"1\" hdrgm:OffsetSDR=\"0\" hdrgm:OffsetHDR=\"0\" hdrgm:HDRCapacityMin=\"0\""
                + " hdrgm:HDRCapacityMax=\"" + most + "\" hdrgm:BaseRenditionIsHDR=\"False\"/>" + XMP_END)
                .getBytes(StandardCharsets.UTF_8));
        int mapSize = map.length + mapInfo.length;
        String item = "<rdf:li rdf:parseType=\"Resource\"><Container:Item Item:Mime=\"image/jpeg\" Item:Semantic=\"";
        byte[] info = segment(0xe1, (XMP + XMP_START
                + " xmlns:Container=\"http://ns.google.com/photos/1.0/container/\""
                + " xmlns:Item=\"http://ns.google.com/photos/1.0/container/item/\"><Container:Directory><rdf:Seq>"
                + item + "Primary\"/></rdf:li>" + item + "GainMap\" Item:Length=\"" + mapSize + "\"/></rdf:li>"
                + "</rdf:Seq></Container:Directory></rdf:Description>" + XMP_END).getBytes(StandardCharsets.UTF_8));

        // the list of the images in the file (CIPA DC-007); its offsets count from the "MM" in it
        int listSize = 90;
        int photoSize = end + info.length + listSize;
        ByteBuffer list = ByteBuffer.allocate(listSize - 4);
        list.put("MPF\0MM".getBytes(StandardCharsets.ISO_8859_1)).putShort((short) 42).putInt(8).putShort((short) 3);
        list.putShort((short) 0xb000).putShort((short) 7).putInt(4).put("0100".getBytes(StandardCharsets.ISO_8859_1));
        list.putShort((short) 0xb001).putShort((short) 4).putInt(1).putInt(2);
        list.putShort((short) 0xb002).putShort((short) 7).putInt(32).putInt(50).putInt(0);
        list.putInt(0x030000).putInt(photoSize).putInt(0).putInt(0);
        list.putInt(0).putInt(mapSize).putInt(photoSize - (head + info.length + 8)).putInt(0);

        ByteBuffer out = ByteBuffer.allocate(photo.length + info.length + listSize + mapSize);
        out.put(photo, 0, head).put(info).put(segment(0xe2, list.array())).put(photo, head, end - head);
        out.put(map, 0, 2).put(mapInfo).put(map, 2, map.length - 2);
        return out.put(photo, end, photo.length - end).array();
    }

    private static int length(byte[] jpeg, int segment) {
        return (jpeg[segment + 2] & 0xff) << 8 | jpeg[segment + 3] & 0xff;
    }

    private static byte[] segment(int marker, byte[] content) {
        return ByteBuffer.allocate(content.length + 4)
                .put((byte) 0xff).put((byte) marker).putShort((short) (content.length + 2)).put(content).array();
    }
}

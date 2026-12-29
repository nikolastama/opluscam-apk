package dev.opluscam.port;

import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.TotalCaptureResult;
import android.hardware.camera2.params.ColorSpaceTransform;
import android.util.Log;
import android.view.Surface;
import com.oplus.ocs.camera.metadata.parameter.CaptureRequestBuilderProxy;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayDeque;
import java.util.Collection;
import java.util.Deque;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.NavigableSet;
import java.util.concurrent.ConcurrentSkipListSet;

/**
 * The series of raw frames from which OnePlus's engine makes a photo. There are two kinds:
 *
 * With darker frames among them, from which the bright parts come. The normal ones get as light what the
 * driver adds to the preview as gain ("DRC").
 *
 * All alike. They are exposed like the preview, so that bright parts are not lost, and the engine learns
 * the gain, with which it brightens the picture itself.
 *
 * In dim light the exposure time is longer than the driver's for an ordinary app: less noise (Exposure.java).
 * Where the preview has reached its highest sensitivity, the driver would take the photo with the preview's
 * short time, at 2x with a quarter of the stock camera's light. Darker frames are always exposed by hand,
 * because the driver would apply their step to the frame after them as well.
 * And the results of all frames get the values that the driver leaves out for an ordinary app.
 */
public final class Raw {
    private static final CaptureResult.Key<Float> GAIN =
            new CaptureResult.Key<>("com.qti.stats_control.drc_gain", float.class);
    /** 1 for a frame taken after the shutter press; the engine ignores the darker steps of any other */
    private static final CaptureResult.Key<Integer> TYPE =
            new CaptureResult.Key<>("com.oplus.feature.frame.type", int.class);
    /** how much of the sensor's picture makes the photo */
    private static final CaptureResult.Key<Float> ZOOM =
            new CaptureResult.Key<>("com.oplus.digital.zoom.ratio", float.class);
    /** four rectangles of left, top, width and height: the user's part, the driver's, the image processor's, all */
    private static final CaptureResult.Key<byte[]> CROP =
            new CaptureResult.Key<>("com.qti.cropregions.crop_regions", byte[].class);
    /** up to here it is the small difference between two lenses, and OnePlus's camera shows the whole picture */
    private static final float NO_ZOOM = 1.03f;
    /** the colour matrix that the driver uses: a number, 1 if it is valid, and nine floats, row by row */
    private static final CaptureResult.Key<byte[]> COLOURS =
            new CaptureResult.Key<>("com.oplus.ofe.ccm", byte[].class);
    /** the driver's tone mapping for its gain */
    private static final CaptureResult.Key<byte[]> TONES =
            new CaptureResult.Key<>("org.quic.camera.gtminfo.OfflineGTMInfo", byte[].class);
    /** frames of one series are sent closer together than this */
    private static final long SERIES_NS = 1_500_000_000L;

    /** how the driver exposes and brightens the preview; light: time times sensitivity, before the gain */
    private record Preview(double light, long time, int sensitivity, float gain, byte[] tones, boolean atLimit) {}

    /** a series, as it was planned: the preview when it began, null if the driver does it all; `longer` as in request() */
    private record Series(Preview preview, boolean alike, long longer) {}

    private static final Series BY_DRIVER = new Series(null, false, 0);

    private static volatile Preview preview;
    private static volatile Series series = BY_DRIVER;  // the last one that began
    private static volatile boolean alike;
    private static volatile boolean running;
    /** which series the last requests belong to: another one may begin before the results of one are there */
    private static final Deque<Map.Entry<CaptureRequest, Series>> SENT = new ArrayDeque<>();
    private static final int SENT_KEPT = 64;
    private static long sent;
    /** the times of the last raw frames, by the clock of the camera: photos may be saved long after they were taken */
    private static final NavigableSet<Long> FRAMES = new ConcurrentSkipListSet<>();
    private static final int FRAMES_KEPT = 300;
    private static final long SAME_FRAME_NS = 20_000_000;

    private Raw() {}

    /** the next series has no darker frames */
    static void alike(boolean value) {
        alike = value;
    }

    /** a preview frame's values, only valid during this call */
    static void preview(CaptureResult frame) {
        Long time = frame.get(CaptureResult.SENSOR_EXPOSURE_TIME);
        Integer sensitivity = frame.get(CaptureResult.SENSOR_SENSITIVITY);
        Integer boost = frame.get(CaptureResult.CONTROL_POST_RAW_SENSITIVITY_BOOST);
        Float gain = Values.get(frame, GAIN);
        if (time != null && sensitivity != null) {
            double light = (double) time * sensitivity * (boost == null ? 100 : boost) / 100;
            boolean atLimit = boost != null && boost > 110;
            preview = new Preview(light, time, sensitivity, gain == null ? 1 : gain, Values.get(frame, TONES), atLimit);
        }
    }

    /** a normal frame's light */
    static double light() {
        Preview p = preview;
        return p == null ? 0 : light(p, alike);
    }

    private static double light(Preview p, boolean alike) {
        double light = alike ? p.light : p.light * p.gain;
        return p.atLimit ? Exposure.atLimit(light) : light;
    }

    /** a photo begins: its frames are a series of their own, however soon they follow the last one's */
    static void begin() {
        running = false;
    }

    /** the frames of a photo, just before they are sent */
    static void sent(List<CaptureRequest> photo) {
        Series s = series;
        synchronized (SENT) {
            for (CaptureRequest request : photo) {
                SENT.addLast(Map.entry(request, s));
            }
            while (SENT.size() > SENT_KEPT) {
                SENT.removeFirst();
            }
        }
    }

    private static Series seriesOf(CaptureRequest request) {
        synchronized (SENT) {
            for (Map.Entry<CaptureRequest, Series> one : SENT) {
                if (one.getKey() == request) {
                    return one.getValue();
                }
            }
        }
        return series;
    }

    /** one frame of a series, just before it is sent; `longer`: exposure time in ns, 0 for the usual. The first one's counts. */
    static void request(CaptureRequestBuilderProxy request, long longer) {
        Integer step = (Integer) request.getParameter(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION);
        Object mode = request.getParameter(CaptureRequest.CONTROL_AE_MODE);
        long now = System.nanoTime();
        // the frames of a series share one builder, which this method may have changed already
        boolean more = running && now - sent < SERIES_NS;
        running = Integer.valueOf(CaptureRequest.CONTROL_AE_MODE_ON).equals(mode)
                || more && Integer.valueOf(CaptureRequest.CONTROL_AE_MODE_OFF).equals(mode);
        if (!running) {
            series = BY_DRIVER;  // with flash
            return;
        }
        if (!more) {
            series = new Series(preview, alike, longer);
        }
        sent = now;
        Preview p = series.preview;
        int darker = step == null ? 0 : step;
        boolean byHand = p != null && (darker < 0 || series.alike || series.longer > 0 || p.atLimit);
        if (!more && p != null) {
            Log.i(Port.TAG, String.format(Locale.ROOT, "raw frames: %s, up to %.1f ms, the preview had %.1f ms, sensitivity %d%s",
                    byHand ? "by hand" : "by the driver", Math.max(series.longer, p.time) / 1e6, p.time / 1e6, p.sensitivity,
                    p.atLimit ? " (its limit)" : ""));
        }
        request.setParameter(CaptureRequest.CONTROL_AE_MODE,
                byHand ? CaptureRequest.CONTROL_AE_MODE_OFF : CaptureRequest.CONTROL_AE_MODE_ON);
        if (byHand) {
            long[] exposure = Exposure.frame(light(p, series.alike), Math.max(series.longer, p.time), p.time,
                    p.atLimit ? p.sensitivity : Integer.MAX_VALUE, darker);
            Log.i(Port.TAG, String.format(Locale.ROOT, "raw frame: %.1f ms, sensitivity %d, step %d", exposure[0] / 1e6, exposure[1], darker));
            request.setParameter(CaptureRequest.SENSOR_EXPOSURE_TIME, exposure[0]);
            request.setParameter(CaptureRequest.SENSOR_SENSITIVITY, (int) exposure[1]);
        }
    }

    /** whether the photo that began at this time was made from raw frames */
    static boolean made(long time) {
        return !FRAMES.subSet(time - SAME_FRAME_NS, time + SAME_FRAME_NS).isEmpty();
    }

    /** a photo's values, before the SDK sees them */
    public static void result(TotalCaptureResult result) {
        Integer step = result.getRequest().get(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION);
        try {
            if (step == null || !isRaw(result.getRequest())) {
                return;
            }
            Long time = result.get(CaptureResult.SENSOR_TIMESTAMP);
            if (time != null && FRAMES.add(time) && FRAMES.size() > FRAMES_KEPT) {
                FRAMES.pollFirst();
            }
            byte[] crop = crop(result);
            Series series = seriesOf(result.getRequest());
            complete(result, step, crop, series);
            for (CaptureResult lens : result.getPhysicalCameraTotalResults().values()) {
                complete(lens, step, crop, series);
            }
        } catch (ReflectiveOperationException | RuntimeException e) {
            Log.w(Port.TAG, "raw frame without its exposure", e);
        }
    }

    /** whether a frame goes to a stream of raw images */
    private static boolean isRaw(CaptureRequest request) throws ReflectiveOperationException {
        for (Object target : (Collection<?>) CaptureRequest.class.getMethod("getTargets").invoke(request)) {
            int format = Hdr.format((Surface) target);
            if (format == ImageFormat.RAW10 || format == ImageFormat.RAW_SENSOR) {
                return true;
            }
        }
        return false;
    }

    private static byte[] crop(TotalCaptureResult result) {
        Float ratio = Values.get(result, ZOOM);
        // the driver's own part of the sensor, for the preview, always from the middle: so this gives the whole
        Rect part = result.get(CaptureResult.LOGICAL_MULTI_CAMERA_ACTIVE_PHYSICAL_SENSOR_CROP_REGION);
        return ratio == null || ratio < NO_ZOOM || part == null ? null
                : crop(roundTo64(part.left + part.right), roundTo64(part.top + part.bottom), ratio);
    }

    private static int roundTo64(int size) {
        return (size + 32) / 64 * 64;
    }

    static byte[] crop(int width, int height, float ratio) {
        int w = Math.round(width / ratio / 8) * 8;
        int h = Math.round(height / ratio / 8) * 8;
        ByteBuffer regions = ByteBuffer.allocate(64).order(ByteOrder.LITTLE_ENDIAN);
        for (int i = 0; i < 3; i++) {
            regions.putInt((width - w) / 2).putInt((height - h) / 2).putInt(w).putInt(h);
        }
        return regions.putInt(0).putInt(0).putInt(width).putInt(height).array();
    }

    /** in some modes the driver's public value is this one, which leaves the colours of the sensor as they are */
    private static final ColorSpaceTransform NEUTRAL = new ColorSpaceTransform(new int[] {1, 1, 0, 1, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1, 0, 1, 1, 1});

    private static ColorSpaceTransform colours(byte[] matrix) {
        if (matrix == null || matrix.length < 40) {
            return null;
        }
        ByteBuffer from = ByteBuffer.wrap(matrix).order(ByteOrder.LITTLE_ENDIAN);
        if (from.getInt() != 1) {
            return null;
        }
        int[] fractions = new int[18];
        for (int i = 0; i < 9; i++) {
            fractions[2 * i] = Math.round(from.getFloat() * 1024);
            fractions[2 * i + 1] = 1024;
        }
        return new ColorSpaceTransform(fractions);
    }

    private static void complete(CaptureResult frame, int step, byte[] crop, Series series) throws ReflectiveOperationException {
        Object data = Values.of(frame);
        Values.set(data, CaptureResult.CONTROL_AE_EXPOSURE_COMPENSATION, step);
        Values.set(data, TYPE, 1);
        if (crop != null) {
            Values.set(data, CROP, crop);
        }
        if (NEUTRAL.equals(frame.get(CaptureResult.COLOR_CORRECTION_TRANSFORM))) {
            ColorSpaceTransform colours = colours(Values.get(frame, COLOURS));
            if (colours != null) {
                Values.set(data, CaptureResult.COLOR_CORRECTION_TRANSFORM, colours);
            }
        }
        Preview p = series.preview;
        if (series.alike && p != null) {
            Values.set(data, GAIN, p.gain);
            if (p.tones != null) {
                Values.set(data, TONES, p.tones);
            }
        }
    }
}

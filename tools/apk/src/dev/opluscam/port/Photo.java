package dev.opluscam.port;

import android.graphics.ImageFormat;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.util.Log;
import com.oplus.ocs.camera.common.surface.SurfaceKey;
import com.oplus.ocs.camera.metadata.parameter.CaptureRequestBuilderProxy;
import java.util.Arrays;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * Photos without the raw-to-image service.
 *
 * The engine plans most photos as a burst of raw frames and lets a camera service turn the merged
 * raw frame into an image. Android gives that service to the phone's own camera app only. So this
 * class changes the plan: the camera driver develops the photo (colours, noise reduction), and the
 * engine does the steps after that (faces, filters, scaling, watermark, encoding).
 * stream_config() in build_apk.py makes the matching change to the streams of each camera mode.
 */
public final class Photo {
    private static final String[] PLANS = {"previewdecision_", "burstShot_previewdecision_"};
    private static final int RAW_SENSOR = 32;
    private static final int RAW10 = 37;
    private static final int RAW12 = 38;
    /** ApsConstant: noise reduction on ordinary images */
    private static final int FEATURE_YUV = 3;
    /** one frame as it is, with Pro's own tones */
    private static final int FEATURE_SINGLE = 1;
    private static final String[] RAW_STEPS = {"raw", "turbo_hdr", "remosaic", "ainr", "dcg_fusion", "supernight", "mfnr", "mfll"};
    private static final CaptureRequest.Key<Integer> DRIVER_MERGE =
            new CaptureRequest.Key<>("org.codeaurora.qcamera3.sessionParameters.enableMFNR", Integer.class);

    /** exposure time first, the automatic exposure finds the sensitivity: the driver merges only automatic photos */
    private static final CaptureRequest.Key<Integer> PRIORITY =
            new CaptureRequest.Key<>("org.codeaurora.qcamera3.iso_exp_priority.select_priority", Integer.class);
    private static final CaptureRequest.Key<Long> PRIORITY_VALUE =
            new CaptureRequest.Key<>("org.codeaurora.qcamera3.iso_exp_priority.use_iso_exp_priority", Long.class);
    /** how fast the phone turns, in radians per second */
    private static final CaptureResult.Key<float[]> TURNING =
            new CaptureResult.Key<>("com.oplus.gyro.data", float[].class);
    /** how far the phone may turn during a frame at 1x: the lens stabiliser takes care of about that much */
    private static final double TURN = 0.008;

    /** which photos get longer frames in dim light: {longest frame in ns, sensitivity that needs no longer one} */
    private static final long[] NIGHT = {160_000_000, 1600};
    private static final long[] ORDINARY = {80_000_000, 3200};

    private static volatile long[] dim;
    /** the exposure time for the next photo, 0 for the driver's own */
    private static volatile long exposure;
    private static double turning;

    private Photo() {}

    /** the engine's plan for the next photo, called for every preview frame */
    public static void plan(Map<String, String> plan) {
        if (plan == null) {
            return;
        }
        String mode = plan.get(PLANS[0] + "capture_mode");
        dim = "night".equals(mode) ? NIGHT
                : "common".equals(mode) || "aiHighPixel".equals(mode) ? ORDINARY : null;
        for (String prefix : PLANS) {
            if (isRaw(plan.get(prefix + "request_format"))) {
                develop(plan, prefix);
            }
            if ("portrait".equals(plan.get(prefix + "capture_mode"))) {
                Portrait.plan(plan, prefix);
            }
        }
    }

    private static boolean isRaw(String format) {
        return is(format, RAW10) || is(format, RAW_SENSOR) || is(format, RAW12);
    }

    private static boolean is(String value, int number) {
        return value != null && value.trim().equals(String.valueOf(number));
    }

    private static void develop(Map<String, String> plan, String prefix) {
        boolean pro = "master".equals(plan.get(prefix + "capture_mode"));
        plan.put(prefix + "request_format", String.valueOf(ImageFormat.YUV_420_888));
        plan.put(prefix + "feature_type", String.valueOf(pro ? FEATURE_SINGLE : FEATURE_YUV));
        plan.replace(prefix + "bracket_mode", "0");
        plan.replace(prefix + "multiframecnt", "1");
        plan.computeIfPresent(prefix + "evlist", (k, v) -> v.replaceAll("[^,]+", "0"));
        plan.computeIfPresent(prefix + "algolist", (k, v) -> withoutRawSteps(v));
    }

    /**
     * Whether a stream surely takes part in a stage. Hi-Res and Long exposure know only raw recipes, and
     * leave out the photo that develop() asks for.
     */
    public static boolean needs(String stage, SurfaceKey stream) {
        return "before_take_picture".equals(stage) && "surface_key_picture".equals(stream.getUsage())
                && stream.getFormat() == ImageFormat.YUV_420_888;
    }

    static String withoutRawSteps(String steps) {
        return Arrays.stream(steps.split(","))
                .filter(step -> Arrays.stream(RAW_STEPS).noneMatch(step::contains))
                .collect(Collectors.joining(","));
    }

    /** a photo request, just before it is sent */
    public static void request(CaptureRequestBuilderProxy request) {
        try {
            request.setParameter(CaptureRequest.NOISE_REDUCTION_MODE, CaptureRequest.NOISE_REDUCTION_MODE_HIGH_QUALITY);
            request.setParameter(DRIVER_MERGE, 1);
            long longer = exposure;
            Object flash = request.getParameter(CaptureRequest.CONTROL_AE_MODE);
            if (longer > 0 && Integer.valueOf(CaptureRequest.CONTROL_AE_MODE_ON).equals(flash)) {
                request.setParameter(PRIORITY, 1);
                request.setParameter(PRIORITY_VALUE, longer);
            }
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "photo request", e);
        }
    }

    /** a preview frame's values, only valid during this call: in dim light the photo gets longer frames */
    public static void preview(CaptureResult frame) {
        long[] limit = dim;
        long longer = 0;
        try {
            Long time = limit == null ? null : frame.get(CaptureResult.SENSOR_EXPOSURE_TIME);
            Integer sensitivity = limit == null ? null : frame.get(CaptureResult.SENSOR_SENSITIVITY);
            float[] turn = limit == null ? null : frame.get(TURNING);
            if (time != null && sensitivity != null && turn != null) {
                Float zoom = frame.get(CaptureResult.CONTROL_ZOOM_RATIO);
                double now = Math.hypot(Math.hypot(turn[0], turn[1]), turn[2]);
                turning = Math.max(now, turning * 0.9);
                longer = longer(time, sensitivity, turning * Math.max(1, zoom == null ? 1 : zoom), limit);
            }
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "preview values", e);
        }
        exposure = longer;
    }

    /** 0 if the frame is long enough */
    static long longer(long time, int sensitivity, double turning, long[] limit) {
        double longest = Math.min(limit[0], TURN / Math.max(turning, 1e-3) * 1e9);
        double wanted = Math.min(longest, (double) time * sensitivity / limit[1]);
        return wanted > time * 1.2 ? (long) wanted : 0;
    }
}

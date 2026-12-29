package dev.opluscam.port;

import android.graphics.ImageFormat;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.util.Log;
import com.oplus.ocs.camera.common.surface.SurfaceKey;
import com.oplus.ocs.camera.common.util.CameraRequestTag;
import com.oplus.ocs.camera.metadata.parameter.CaptureRequestBuilderProxy;
import java.util.Arrays;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * The engine's plan for each photo, and the requests for it.
 *
 * The engine plans most photos as a series of raw frames, which it merges (Raw.java prepares the frames). Its
 * last step belongs to a camera service that only the phone's own camera app may use: the library in isp/
 * does it here. MASTER, Hi-Res and Long exposure need more of that service, or raw frames that apps don't get:
 * there the camera driver develops the photo and the engine does the steps after that. The same goes for the
 * photos of a fast series (shutter held down): merging takes a second for each. stream_config() in
 * build_apk.py makes the streams for both.
 */
public final class Photo {
    private static final String[] PLANS = {"previewdecision_", "burstShot_previewdecision_"};
    private static final int RAW_SENSOR = 32;
    private static final int RAW10 = 37;
    private static final int RAW12 = 38;
    private static final String MASTER = "master";
    /** the engine's own way to merge raw frames */
    private static final String MERGE = "turbo_hdr";
    /** when it is busy it takes this one instead, which needs the camera service */
    private static final String SERVICE_MERGE = "aps_algo_mfnr";
    /** the plan for its own way, a series of equal frames; the list of steps is the one it had last */
    private static final Map<String, String> MERGE_PLAN = Map.of(
            "feature_type", "48", "bracket_mode", "25", "multiframecnt", "5",
            "mfsr_frame_count", "0", "precollect_frame_count", "4", "zsl_frame_cnt", "4", "scene_mode", "34");
    private static final Set<String> BY_DRIVER = Set.of(MASTER, "aiHighPixel", "longExposure");
    /** ApsConstant: noise reduction on ordinary images */
    private static final int FEATURE_YUV = 3;
    /** one frame as it is, with MASTER's own tones */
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
    /** the same for raw frames, which OnePlus's camera takes this long as well */
    private static final long[] RAW_DARK = {110_000_000, 800};
    private static final long[] RAW_BRIGHT = {50_000_000, 800};
    /** the engine's number for a series with darker frames */
    private static final String DARK_SERIES = "28";
    /**
     * The engine's number for a merge that keeps bright parts. In dim light it would choose others, which take
     * the darkest frame as the pattern for the photo, unless the driver has a sensor mode that apps don't get.
     */
    private static final String HDR_SCENE = "4";

    private static volatile String mergeSteps = "aps_algo_" + MERGE;
    private static volatile boolean raw;
    /** the photo that is being taken: made from raw frames, one of a fast series */
    private static volatile boolean fromRaw;
    private static volatile boolean fast;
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
            String steps = plan.getOrDefault(prefix + "algolist", "");
            if (steps.contains(MERGE)) {
                mergeSteps = steps;
            } else if (steps.contains(SERVICE_MERGE) && isRaw(plan.get(prefix + "request_format"))) {
                MERGE_PLAN.forEach((key, value) -> plan.replace(prefix + key, value));
                plan.replace(prefix + "algolist", mergeSteps);
            }
        }
        raw = isRaw(plan.get(PLANS[0] + "request_format")) && !byDriver(plan, PLANS[0]);
        if (raw) {
            boolean darker = DARK_SERIES.equals(plan.get(PLANS[0] + "bracket_mode"));
            boolean still = "0".equals(plan.getOrDefault(PLANS[0] + "asd_moving_object", "0"));
            Raw.alike(!darker);
            dim = still && darker ? RAW_DARK : RAW_BRIGHT;
        }
        for (String prefix : PLANS) {
            if (isRaw(plan.get(prefix + "request_format"))) {
                if (byDriver(plan, prefix)) {
                    develop(plan, prefix);
                } else {
                    plan.replace(prefix + "turboraw_scene", HDR_SCENE);
                }
            }
            if ("portrait".equals(plan.get(prefix + "capture_mode"))) {
                Portrait.plan(plan, prefix);
            }
        }
    }

    private static boolean byDriver(Map<String, String> plan, String prefix) {
        return BY_DRIVER.contains(plan.get(prefix + "capture_mode")) || prefix.equals(PLANS[1])
                || !plan.getOrDefault(prefix + "algolist", "").contains(MERGE);
    }

    private static boolean isRaw(String format) {
        return is(format, RAW10) || is(format, RAW_SENSOR) || is(format, RAW12);
    }

    private static boolean is(String value, int number) {
        return value != null && value.trim().equals(String.valueOf(number));
    }

    private static void develop(Map<String, String> plan, String prefix) {
        boolean pro = MASTER.equals(plan.get(prefix + "capture_mode"));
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

    /** a photo begins, whose requests come next */
    public static void begin(CameraRequestTag photo) {
        fromRaw = raw && isRaw(String.valueOf(photo.mRequestFormat));
        fast = raw && !fromRaw;
        if (photo.mCaptureBuild == null) {  // else the same photo is sent once more, with the requests from before
            Raw.begin();
        }
    }

    /** a photo request, just before it is sent */
    public static void request(CaptureRequestBuilderProxy request) {
        try {
            if (fromRaw) {
                Raw.request(request, exposure);
                return;
            }
            if (fast) {
                return;  // the driver takes half a second for each merged photo
            }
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
            Raw.preview(frame);
            Long time = limit == null ? null : frame.get(CaptureResult.SENSOR_EXPOSURE_TIME);
            Integer sensitivity = limit == null ? null : frame.get(CaptureResult.SENSOR_SENSITIVITY);
            float[] turn = limit == null ? null : Values.get(frame, TURNING);
            if (time != null && sensitivity != null && turn != null) {
                Float zoom = frame.get(CaptureResult.CONTROL_ZOOM_RATIO);
                double now = Math.hypot(Math.hypot(turn[0], turn[1]), turn[2]);
                turning = Math.max(now, turning * 0.9);
                longer = longer(time, raw ? (int) (Raw.light() / time) : sensitivity, turning * Math.max(1, zoom == null ? 1 : zoom), limit);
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

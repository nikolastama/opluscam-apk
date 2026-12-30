package dev.opluscam.port;

import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.TotalCaptureResult;
import android.util.Log;
import android.view.Surface;
import com.oplus.ocs.camera.metadata.parameter.CaptureRequestBuilderProxy;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;

/**
 * LAB ONLY, never in a release: does the driver take two exposures at once if a request asks for it?
 *
 * Only `build_apk.py --probe` has this class and the calls to it (probe.py). It does what probe.txt says, which it
 * reads once when the app starts, and logs what the driver answers. Without that file it only logs.
 */
public final class Probe {
    private static final String TAG = "OplusCamProbe";
    private static final String FILE = "/sdcard/Android/data/dev.opluscam.app/files/probe.txt";
    private static final String PLAN = "previewdecision_";
    /** the preview's values are looked at once in so many frames */
    private static final int EVERY = 30;

    private static final ProbeFile ASKED = read();
    /** what was logged last, by its name */
    private static final Map<String, String> LAST = new ConcurrentHashMap<>();
    private static int frames;

    private Probe() {}

    private static ProbeFile read() {
        List<String> lines = List.of();
        try {
            lines = Files.readAllLines(new File(FILE).toPath());
            Log.i(TAG, FILE + ": " + lines);
        } catch (IOException | RuntimeException e) {
            Log.w(TAG, "changes nothing, only logs: " + e);
        }
        ProbeFile asked = new ProbeFile(lines);
        for (String line : asked.wrong) {
            Log.e(TAG, "NOT UNDERSTOOD, the test is not valid: " + line);
        }
        return asked;
    }

    /** the engine's plan, after Photo.plan() */
    public static void plan(Map<String, String> plan) {
        try {
            if (plan == null) {
                return;
            }
            Map<String, String> shown = new TreeMap<>();
            plan.forEach((key, value) -> {
                String name = key.toLowerCase(Locale.ROOT);
                if (key.startsWith(PLAN) && (name.contains("dol") || name.contains("sensor_mode") || name.contains("feature_type")
                        || name.contains("bracket_mode") || name.contains("turboraw") || name.contains("request_format")
                        || name.contains("multiframecnt") || name.contains("algolist") || name.contains("capture_mode"))) {
                    shown.put(key.substring(PLAN.length()), value);
                }
            });
            changed("the engine's plan", shown.toString());
            if (!"common".equals(plan.get(PLAN + "capture_mode")) || !isRaw(plan.get(PLAN + "request_format"))) {
                return;
            }
            ASKED.plan.forEach((key, value) -> {
                if (plan.containsKey(PLAN + key)) {
                    plan.put(PLAN + key, value);
                    changed("plan " + key, value);
                } else {
                    changed("plan " + key, "NOT SET, the plan has no such entry");
                }
            });
        } catch (Throwable e) {
            Log.e(TAG, "plan", e);
        }
    }

    private static boolean isRaw(String format) {
        return format != null && List.of("32", "37", "38").contains(format.trim());
    }

    /** a session's or the preview's request, just before it is built */
    public static void preview(CaptureRequestBuilderProxy request) {
        set(request, "preview");
    }

    /** a photo's request, after Photo.request() */
    public static void photo(CaptureRequestBuilderProxy request) {
        set(request, "photo");
        try {
            if (ASKED.autoExposure && Integer.valueOf(CaptureRequest.CONTROL_AE_MODE_OFF)
                    .equals(request.getParameter(CaptureRequest.CONTROL_AE_MODE))) {
                request.setParameter(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON);
                changed("photo exposure", "by the driver");
            }
        } catch (Throwable e) {
            Log.e(TAG, "exposure", e);
        }
    }

    private static void set(CaptureRequestBuilderProxy request, String which) {
        for (ProbeFile.Tag tag : ASKED.tags) {
            String what = which + " request, " + tag.name() + (tag.index() < 0 ? "" : "[" + tag.index() + "]");
            try {
                @SuppressWarnings({"unchecked", "rawtypes"})
                CaptureRequest.Key<Object> key = new CaptureRequest.Key(tag.name(), tag.kind());
                Object value = tag.apply(tag.index() < 0 ? null : request.getParameter(key));
                if (value == null) {
                    changed(what, "NOT SET, the request has no such element yet");
                    continue;
                }
                request.setParameter(key, value);
                changed(what, "now " + ProbeFile.show(request.getParameter(key)));
            } catch (Throwable e) {
                changed(what, "NOT SET: " + e);
            }
        }
    }

    /** a preview frame, only valid during this call */
    public static void seen(CaptureResult frame) {
        if (frames++ % EVERY == 0) {
            try {
                show("preview", frame, false);
            } catch (Throwable e) {
                Log.e(TAG, "preview", e);
            }
        }
    }

    /** a photo frame */
    public static void taken(TotalCaptureResult frame) {
        try {
            CaptureRequest request = frame.getRequest();
            StringBuilder formats = new StringBuilder();
            for (Object target : (Collection<?>) CaptureRequest.class.getMethod("getTargets").invoke(request)) {
                formats.append(String.format(" 0x%x", Hdr.format((Surface) target)));
            }
            Long time = frame.get(CaptureResult.SENSOR_EXPOSURE_TIME);
            Log.i(TAG, String.format(Locale.ROOT, "photo frame %d: to formats%s, %.2f ms, sensitivity %s, AE mode %s, step %s",
                    frame.getFrameNumber(), formats, time == null ? 0 : time / 1e6, frame.get(CaptureResult.SENSOR_SENSITIVITY),
                    request.get(CaptureRequest.CONTROL_AE_MODE), request.get(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION)));
            boolean proof = show("photo", frame, true);
            for (Map.Entry<String, TotalCaptureResult> lens : frame.getPhysicalCameraTotalResults().entrySet()) {
                proof |= show("photo, camera " + lens.getKey(), lens.getValue(), true);
            }
            Log.i(TAG, "photo frame " + frame.getFrameNumber() + (proof ? ": the driver reports TWO EXPOSURES"
                    : ": no sign of two exposures"));
        } catch (Throwable e) {
            Log.e(TAG, "photo frame", e);
        }
    }

    /** logs the frame's values about sensor modes and exposures; whether one of them proves two exposures */
    private static boolean show(String which, CaptureResult frame, boolean always) {
        boolean proof = false;
        for (CaptureResult.Key<?> key : frame.getKeys()) {
            String name = key.getName();
            String lower = name.toLowerCase(Locale.ROOT);
            if (lower.contains("dol") || lower.contains("sensor.mode") || lower.contains("ais.state")) {
                Object value = Values.get(frame, key);
                boolean own = ASKED.tags.stream().anyMatch(tag -> tag.name().equals(name));
                String text = ProbeFile.show(value) + (own ? " (asked for by the probe, may be an echo)" : "");
                if (always) {
                    Log.i(TAG, which + " result, " + name + ": " + text);
                } else {
                    changed(which + " result, " + name, text);
                }
                proof |= ASKED.proof(name, value);
            }
        }
        return proof;
    }

    private static void changed(String what, String value) {
        if (!value.equals(LAST.put(what, value))) {
            Log.i(TAG, what + ": " + value);
        }
    }
}

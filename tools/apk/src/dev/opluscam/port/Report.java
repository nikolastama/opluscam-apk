package dev.opluscam.port;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.params.DynamicRangeProfiles;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.os.Build;
import android.system.Os;
import android.system.OsConstants;
import android.util.Log;
import android.util.Range;
import android.util.Size;
import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.Date;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Collectors;

/**
 * What this phone's camera driver offers to an app, and what went wrong: a text that the user can send with a bug
 * report. It has no photos, places, accounts or serial numbers. "Report" in the menu of the camera's icon makes it.
 */
final class Report {
    private static final int LINES = 400;
    /** Android passes on texts of up to about this size */
    private static final int LONGEST = 100_000;

    private static final Map<String, Integer> FORMATS = new LinkedHashMap<>();

    static {
        FORMATS.put("RAW10", ImageFormat.RAW10);
        FORMATS.put("RAW12", ImageFormat.RAW12);
        FORMATS.put("RAW16", ImageFormat.RAW_SENSOR);
        FORMATS.put("YUV", ImageFormat.YUV_420_888);
        FORMATS.put("P010", ImageFormat.YCBCR_P010);
        FORMATS.put("JPEG", ImageFormat.JPEG);
        FORMATS.put("JPEG_R", ImageFormat.JPEG_R);
        FORMATS.put("HEIC", ImageFormat.HEIC);
    }

    private Report() {}

    static void share(Activity from) {
        new Thread(() -> {
            String text = text(from);
            try {
                Files.write(new File(from.getExternalFilesDir(null), "report.txt").toPath(), text.getBytes(StandardCharsets.UTF_8));
            } catch (IOException | RuntimeException e) {
                Log.w(Port.TAG, "report", e);
            }
            String part = text.substring(0, Math.min(LONGEST, text.length()));
            Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain")
                    .putExtra(Intent.EXTRA_SUBJECT, "OplusCam report").putExtra(Intent.EXTRA_TEXT, part);
            from.runOnUiThread(() -> Safe.startActivity(from, Intent.createChooser(send, "OplusCam report")));
        }, "report").start();
    }

    private interface Part {
        void write(StringBuilder out) throws Exception;
    }

    /** one part that fails must not cost the others */
    private static void add(StringBuilder out, String title, Part part) {
        out.append("\n== ").append(title).append('\n');
        try {
            part.write(out);
        } catch (Exception | LinkageError e) {
            out.append("failed: ").append(e).append('\n');
        }
    }

    static String text(Context c) {
        StringBuilder out = new StringBuilder("OplusCam report, ").append(new Date()).append('\n');
        add(out, "phone", o -> {
            line(o, "build", Build.FINGERPRINT);
            line(o, "device", Build.MANUFACTURER + " " + Build.MODEL + " (" + Build.DEVICE + "), " + Build.SOC_MODEL);
            line(o, "Android", Build.VERSION.RELEASE + " (" + Build.VERSION.SDK_INT + "), patch " + Build.VERSION.SECURITY_PATCH);
            line(o, "page size", Os.sysconf(OsConstants._SC_PAGESIZE));
        });
        add(out, "app", o -> {
            PackageInfo app = c.getPackageManager().getPackageInfo(c.getPackageName(), PackageManager.GET_PERMISSIONS);
            line(o, "version", app.versionName + " (" + app.getLongVersionCode() + "), updated " + new Date(app.lastUpdateTime));
            line(o, "framework access", HiddenApi.unlocked);
            line(o, "files", Port.failure == null ? "ready" : Port.failure);
            line(o, "OnePlus driver", Check.hasDriver(c));
            line(o, "values the driver lacks", Values.missing());
            StringBuilder denied = new StringBuilder();
            for (String p : app.requestedPermissions) {
                if (p.startsWith("android.permission.") && c.checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) {
                    denied.append(p.substring("android.permission.".length())).append(' ');
                }
            }
            line(o, "not granted", denied);
        });
        add(out, "last ends of the app", o -> {
            for (ApplicationExitInfo end : c.getSystemService(ActivityManager.class).getHistoricalProcessExitReasons(null, 0, 8)) {
                o.append(new Date(end.getTimestamp())).append(": reason ").append(end.getReason()).append(", status ")
                        .append(end.getStatus()).append(", ").append(end.getDescription()).append('\n');
            }
        });
        add(out, "cameras", o -> cameras(o, c.getSystemService(CameraManager.class)));
        add(out, "log", Report::log);
        return out.toString();
    }

    private static void line(StringBuilder out, String name, Object value) {
        out.append(name).append(": ").append(value).append('\n');
    }

    private static void cameras(StringBuilder out, CameraManager manager) throws CameraAccessException {
        Set<String> ids = new TreeSet<>();
        for (String id : manager.getCameraIdList()) {
            ids.add(id);
            ids.addAll(manager.getCameraCharacteristics(id).getPhysicalCameraIds());
        }
        for (String id : ids) {
            add(out, "camera " + id, o -> camera(o, manager, id));
        }
        line(out, "at the same time", manager.getConcurrentCameraIds());
    }

    private static void camera(StringBuilder out, CameraManager manager, String id) throws CameraAccessException {
        CameraCharacteristics c = manager.getCameraCharacteristics(id);
        line(out, "facing, level", c.get(CameraCharacteristics.LENS_FACING) + ", "
                + c.get(CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL));
        line(out, "lenses", c.getPhysicalCameraIds());
        line(out, "focal lengths, apertures", Arrays.toString(c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS))
                + ", " + Arrays.toString(c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_APERTURES)));
        line(out, "zoom", c.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE));
        line(out, "pixels", c.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE) + ", at most "
                + c.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE_MAXIMUM_RESOLUTION));
        line(out, "exposure time, sensitivity", c.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE) + ", "
                + c.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE));
        line(out, "capabilities", Arrays.toString(c.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES)));
        line(out, "exposure modes", Arrays.toString(c.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_MODES)));
        line(out, "video stabilisation", Arrays.toString(c.get(CameraCharacteristics.CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES)));
        line(out, "optical stabilisation, its data", Arrays.toString(c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_OPTICAL_STABILIZATION))
                + ", " + Arrays.toString(c.get(CameraCharacteristics.STATISTICS_INFO_AVAILABLE_OIS_DATA_MODES)));
        line(out, "lens position, rotation, calibration", Arrays.toString(c.get(CameraCharacteristics.LENS_POSE_TRANSLATION)) + ", "
                + Arrays.toString(c.get(CameraCharacteristics.LENS_POSE_ROTATION)) + ", "
                + Arrays.toString(c.get(CameraCharacteristics.LENS_INTRINSIC_CALIBRATION)));
        line(out, "clock", c.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE));
        DynamicRangeProfiles hdr = c.get(CameraCharacteristics.REQUEST_AVAILABLE_DYNAMIC_RANGE_PROFILES);
        line(out, "10-bit profiles", hdr == null ? null : hdr.getSupportedProfiles());
        sizes(out, "", c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP));
        sizes(out, "every pixel: ", c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP_MAXIMUM_RESOLUTION));
        out.append("extensions: ");
        try {
            out.append(manager.getCameraExtensionCharacteristics(id).getSupportedExtensions());
        } catch (IllegalArgumentException e) {
            out.append("none, ").append(e.getMessage());  // a lens that can't be opened by itself
        }
        List<String> own = c.getKeys().stream().map(CameraCharacteristics.Key::getName)
                .filter(name -> !name.startsWith("android.")).sorted().collect(Collectors.toList());
        out.append('\n').append(own.size()).append(" values of the driver: ").append(String.join(" ", own)).append('\n');
    }

    /** the three largest sizes of each format, and the fast ones for slow motion */
    private static void sizes(StringBuilder out, String title, StreamConfigurationMap map) {
        if (map == null) {
            line(out, title + "sizes", null);
            return;
        }
        for (Map.Entry<String, Integer> format : FORMATS.entrySet()) {
            Set<Size> all = new TreeSet<>((a, b) -> b.getWidth() * b.getHeight() != a.getWidth() * a.getHeight()
                    ? Integer.compare(b.getWidth() * b.getHeight(), a.getWidth() * a.getHeight())
                    : Integer.compare(b.getWidth(), a.getWidth()));
            for (Size[] some : new Size[][] {map.getOutputSizes(format.getValue()), map.getHighResolutionOutputSizes(format.getValue())}) {
                if (some != null) {
                    all.addAll(Arrays.asList(some));
                }
            }
            if (!all.isEmpty()) {
                line(out, title + format.getKey(), all.stream().limit(3).map(Size::toString).collect(Collectors.joining(" ")));
            }
        }
        for (Size size : map.getHighSpeedVideoSizes()) {
            Range<Integer>[] rates = map.getHighSpeedVideoFpsRangesFor(size);
            line(out, title + "slow motion " + size, Arrays.toString(rates));
        }
    }

    /** the last lines of the port and of crashes; Android shows an app only its own */
    private static void log(StringBuilder out) throws IOException {
        Process p = new ProcessBuilder("logcat", "-d", "-v", "time", "-s", Port.TAG + ":V", "AndroidRuntime:E", "DEBUG:F", "libc:F")
                .redirectErrorStream(true).start();
        Deque<String> last = new ArrayDeque<>();
        try (BufferedReader lines = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
            for (String line; (line = lines.readLine()) != null; ) {
                last.addLast(line);
                if (last.size() > LINES) {
                    last.removeFirst();
                }
            }
        }
        last.forEach(line -> out.append(line).append('\n'));
    }
}

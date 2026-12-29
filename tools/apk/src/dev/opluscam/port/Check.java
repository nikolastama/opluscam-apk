package dev.opluscam.port;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Process;
import android.util.Log;
import java.util.Arrays;

/**
 * Whether the camera can work on this phone at all. It needs OnePlus's own camera driver, which no app can bring.
 * Without it the engine would wait for values that never come, so the user gets a word about it instead.
 */
final class Check {
    /** values that every version of OnePlus's driver has; one that is known is enough */
    private static final String[] DRIVER = {
        "com.oplus.digital.zoom.ratio", "com.oplus.feature.frame.type", "com.oplus.gyro.data", "com.oplus.camera.mode",
    };
    private static final String PASSED = "driver of";
    private static final String IGNORED = "no driver on";

    /**
     * The camera asks for the first one only. The ROM gives the others to its own camera, so without them this one
     * takes it that the user has refused, and goes no further than the phone's settings.
     */
    private static final String[] PERMISSIONS = {
        Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO,
        Manifest.permission.READ_MEDIA_IMAGES, Manifest.permission.READ_MEDIA_VIDEO,
    };
    private static final String ASKED = "asked for permissions";
    /** the OnePlus 15's chip: never keep that phone out */
    private static final String CHIP = "SM8850";

    private static Application app;

    private Check() {}

    /** called when the app starts */
    static void start(Application a) {
        app = a;
    }

    /** what keeps the camera from working, in the user's words, or null */
    static String problem() {
        if (Port.failure != null) {
            return Port.failure;
        }
        if (app == null || "OnePlus".equalsIgnoreCase(Build.MANUFACTURER) && Build.SOC_MODEL.startsWith(CHIP)
                || settings(app).getAll().containsValue(Build.FINGERPRINT)) {
            return null;
        }
        if (hasDriver(app)) {
            settings(app).edit().putString(PASSED, Build.FINGERPRINT).apply();
            return null;
        }
        return "This camera needs OnePlus's own camera driver, and this phone or ROM doesn't have it. No app can add"
                + " a driver, so photos and videos won't work here.\n\nIt is made for the OnePlus 15 with OxygenOS,"
                + " ColorOS or a custom ROM that has their camera driver.";
    }

    /** the user wants to try it all the same, until the next update of the ROM */
    static void ignore(Context c) {
        settings(c).edit().putString(IGNORED, Build.FINGERPRINT).apply();
    }

    private static SharedPreferences settings(Context c) {
        return c.getSharedPreferences("port.check", Context.MODE_PRIVATE);
    }

    /** also true if there is no telling */
    static boolean hasDriver(Context c) {
        try {
            CameraManager manager = c.getSystemService(CameraManager.class);
            for (String id : manager.getCameraIdList()) {
                CameraCharacteristics camera = manager.getCameraCharacteristics(id);
                for (String name : DRIVER) {
                    try {
                        // each driver has its own list of names, which only a camera's own values lead to
                        camera.get(new CameraCharacteristics.Key<>(name, byte[].class));
                        return true;
                    } catch (IllegalArgumentException e) {
                        Log.i(Port.TAG, "camera " + id + " doesn't know " + name);
                    } catch (RuntimeException e) {
                        return true;  // known, but not as these bytes
                    }
                }
            }
            return false;
        } catch (CameraAccessException | RuntimeException e) {
            Log.w(Port.TAG, "can't check the driver", e);
            return true;
        }
    }

    /** whether Android's questions about permissions have to come first; the user answers them once */
    static boolean mustAsk() {
        return app != null && !settings(app).getBoolean(ASKED, false) && missing(app).length > 0
                && !app.getSystemService(KeyguardManager.class).isKeyguardLocked();
    }

    private static String[] missing(Context c) {
        return Arrays.stream(PERMISSIONS).filter(p -> c.checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED)
                .toArray(String[]::new);
    }

    /** stands in for the camera's screens until the user has answered; then the camera takes over */
    public static final class Ask extends Activity {
        @Override
        protected void onCreate(Bundle state) {
            super.onCreate(state);
            if (state == null) {
                requestPermissions(missing(this), 1);
            }
        }

        @Override
        public void onRequestPermissionsResult(int request, String[] permissions, int[] answers) {
            // no answers: the question was taken away, so it comes again at the next start
            if (answers.length > 0) {
                settings(this).edit().putBoolean(ASKED, true).apply();
                recreate();
            } else {
                finish();
            }
        }
    }

    /** stands in for the camera's screens as long as there is a problem */
    public static final class Notice extends Activity {
        private boolean again;
        private AlertDialog box;

        @Override
        protected void onResume() {
            super.onResume();
            String problem = problem();
            if (problem == null) {
                recreate();
                return;
            }
            if (box != null && box.isShowing()) {
                return;
            }
            AlertDialog.Builder builder = new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                    .setTitle("The camera can't start")
                    .setMessage(problem)
                    .setPositiveButton("Close", null)
                    .setNeutralButton("Report", (d, w) -> {
                        again = true;
                        Report.share(this);
                    })
                    .setOnDismissListener(d -> {
                        if (!again) {
                            finish();
                            if (Port.failure != null) {
                                // the files are set up when the app's process starts
                                getWindow().getDecorView().postDelayed(() -> Process.killProcess(Process.myPid()), 500);
                            }
                        }
                        again = false;
                    });
            if (Port.failure == null) {
                builder.setNegativeButton("Try anyway", (d, w) -> {
                    again = true;
                    ignore(this);
                    recreate();
                });
            }
            box = builder.show();
        }
    }
}

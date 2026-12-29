package dev.opluscam.port;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.content.Context;
import android.content.SharedPreferences;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraManager;
import android.os.Build;
import android.os.Process;
import android.util.Log;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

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
        if (app == null || settings(app).getAll().containsValue(Build.FINGERPRINT)) {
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
            // the list of the driver's values comes with the first question to the camera service
            c.getSystemService(CameraManager.class).getCameraIdList();
            Method tag = Class.forName("android.hardware.camera2.impl.CameraMetadataNative").getMethod("getTag", String.class);
            for (String name : DRIVER) {
                try {
                    tag.invoke(null, name);
                    return true;
                } catch (InvocationTargetException e) {
                    Log.i(Port.TAG, "no " + name + ": " + e.getCause());
                }
            }
            return false;
        } catch (CameraAccessException | ReflectiveOperationException | RuntimeException e) {
            Log.w(Port.TAG, "can't check the driver", e);
            return true;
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

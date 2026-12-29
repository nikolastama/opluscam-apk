package dev.opluscam.port;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.TextView;
import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;

/**
 * The gallery app behind the picture of the last photo.
 *
 * OnePlus's camera and gallery work together in a way that is closed to other apps. Here any gallery
 * app does: the user picks one when the camera first starts. "Gallery app" in the menu of the
 * camera's icon asks again, and so does the camera if that app is gone.
 */
public final class Gallery implements Application.ActivityLifecycleCallbacks {
    private static final String CAMERA = "com.oplus.camera.Camera";
    private static final String CHOOSE = "dev.opluscam.app.CHOOSE_GALLERY";
    private static final String REPORT = "dev.opluscam.app.REPORT";
    private static final String CHOICE = "gallery";
    private static final String REVIEW = "com.android.camera.action.REVIEW";

    private final Handler main = new Handler(Looper.getMainLooper());
    private Activity front;
    private boolean asked;

    /** the user tapped a photo that isn't saved yet */
    private static volatile boolean waiting;
    /** the timer that ends the video of a live photo when no more frames come */
    private static volatile WeakReference<Runnable> clip = new WeakReference<>(null);

    private Gallery() {}

    /** called when the app starts */
    public static void start(Application app) {
        Check.start(app);
        app.registerActivityLifecycleCallbacks(new Gallery());
    }

    /** the video of a live photo got a frame, and set this timer anew */
    public static void clip(Runnable idle) {
        if (clip.get() != idle) {
            clip = new WeakReference<>(idle);
        }
    }

    /**
     * The gallery opens once the photo is saved, and a live photo once its video is. But the tap stops the
     * preview, so the video gets no more frames, and it would wait five seconds for them.
     */
    public static void await() {
        waiting = true;
        Runnable idle = clip.get();
        if (idle != null) {
            new Handler(Looper.getMainLooper()).post(idle);
        }
    }

    /** how often the video has waited for frames; more than it ever does when it shall end now */
    public static int waits(int waits) {
        return waiting ? 1000 : waits;
    }

    /** shows a photo or video, in the chosen app if there is one */
    public static void open(Activity from, Intent view) {
        waiting = false;
        String app = choice(from);
        if (app == null) {
            choose(from, () -> open(from, view));
            return;
        }
        // with REVIEW, a gallery shows the photo among the camera's others
        for (String action : new String[] {REVIEW, Intent.ACTION_VIEW}) {
            try {
                from.startActivity(new Intent(view).setAction(action).setPackage(app));
                return;
            } catch (ActivityNotFoundException | SecurityException e) {
                Log.i(Port.TAG, app + " doesn't take " + action);
            }
        }
        Safe.startActivity(from, view);
    }

    private static SharedPreferences settings(Context c) {
        return c.getSharedPreferences("port", Context.MODE_PRIVATE);
    }

    /** the chosen app, or the only one there is; null if the user has to say */
    private static String choice(Context c) {
        List<ResolveInfo> apps = apps(c);
        String chosen = settings(c).getString(CHOICE, null);
        for (ResolveInfo app : apps) {
            if (apps.size() == 1 || app.activityInfo.packageName.equals(chosen)) {
                return app.activityInfo.packageName;
            }
        }
        return null;
    }

    /** the apps that show the phone's photos, one entry for each */
    private static List<ResolveInfo> apps(Context c) {
        Intent view = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(Uri.parse("content://media/external/images/media/1"), "image/jpeg");
        List<ResolveInfo> out = new ArrayList<>();
        for (ResolveInfo app : c.getPackageManager().queryIntentActivities(view, PackageManager.MATCH_DEFAULT_ONLY)) {
            String name = app.activityInfo.packageName;
            if (app.activityInfo.exported && !name.equals(c.getPackageName())
                    && out.stream().noneMatch(o -> o.activityInfo.packageName.equals(name))) {
                out.add(app);
            }
        }
        return out;
    }

    private static void choose(Activity a, Runnable then) {
        PackageManager pm = a.getPackageManager();
        List<ResolveInfo> apps = apps(a);
        AlertDialog.Builder box = new AlertDialog.Builder(a, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("Choose your gallery app");
        if (apps.isEmpty()) {
            box.setMessage("There is no app on this phone that shows photos.").setPositiveButton(android.R.string.ok, null).show();
            return;
        }
        int gap = Math.round(16 * a.getResources().getDisplayMetrics().density);
        box.setAdapter(new ArrayAdapter<ResolveInfo>(a, android.R.layout.simple_list_item_1, apps) {
            @Override
            public View getView(int at, View old, ViewGroup list) {
                TextView line = (TextView) super.getView(at, old, list);
                line.setText(getItem(at).activityInfo.applicationInfo.loadLabel(pm));
                Drawable icon = getItem(at).activityInfo.applicationInfo.loadIcon(pm);
                icon.setBounds(0, 0, 2 * gap, 2 * gap);
                line.setCompoundDrawablesRelative(icon, null, null, null);
                line.setCompoundDrawablePadding(gap);
                return line;
            }
        }, (dialog, at) -> {
            settings(a).edit().putString(CHOICE, apps.get(at).activityInfo.packageName).apply();
            then.run();
        }).show();
    }

    @Override
    public void onActivityResumed(Activity a) {
        if (!a.getClass().getName().equals(CAMERA)) {
            return;
        }
        if (REPORT.equals(a.getIntent().getAction())) {
            a.getIntent().setAction(Intent.ACTION_MAIN);
            Report.share(a);
            return;
        }
        boolean wanted = CHOOSE.equals(a.getIntent().getAction());
        if (wanted) {
            a.getIntent().setAction(Intent.ACTION_MAIN);
        }
        front = a;
        waiting = false;
        main.post(() -> ask(a, wanted));
    }

    @Override
    public void onActivityPaused(Activity a) {
        front = null;
    }

    /** once the camera is on screen, and not under one of Android's questions about permissions */
    private void ask(Activity a, boolean wanted) {
        if (front != a || asked && !wanted) {
            return;
        }
        if (!a.hasWindowFocus() || a.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            main.postDelayed(() -> ask(a, wanted), 500);
            return;
        }
        asked = true;
        shortcuts(a);
        if (wanted || choice(a) == null) {
            choose(a, () -> {});
        }
    }

    /** "Report" and "Gallery app" in the menu of the camera's icon */
    private static void shortcuts(Activity a) {
        shortcut(a, "report", "Report", REPORT);
        if (apps(a).size() > 1) {
            shortcut(a, CHOICE, "Gallery app", CHOOSE);
        }
    }

    private static void shortcut(Activity a, String id, String label, String action) {
        try {
            a.getSystemService(ShortcutManager.class).pushDynamicShortcut(new ShortcutInfo.Builder(a, id)
                    .setShortLabel(label)
                    .setIcon(Icon.createWithResource(a, a.getApplicationInfo().icon))
                    .setIntent(new Intent(action).setClassName(a, CAMERA))
                    .build());
        } catch (RuntimeException e) {
            Log.w(Port.TAG, "no menu entry " + label, e);
        }
    }

    @Override public void onActivityCreated(Activity a, Bundle b) {}
    @Override public void onActivityStarted(Activity a) {}
    @Override public void onActivityStopped(Activity a) {}
    @Override public void onActivitySaveInstanceState(Activity a, Bundle b) {}
    @Override public void onActivityDestroyed(Activity a) {}
}

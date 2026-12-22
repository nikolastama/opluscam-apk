package dev.opluscam.port;

import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.ContentProviderClient;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.ServiceConnection;
import android.database.ContentObserver;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.provider.Settings;
import android.util.Log;
import java.util.concurrent.Executor;

/**
 * The camera's calls that Android, or a ROM without OnePlus's other apps, may refuse. The build
 * points them here (code_patches.py) where the camera itself has no handler for that, so that a
 * refusal is a line in the log and Android's own answer for "not available", and not a crash.
 */
public final class Safe {
    private Safe() {}

    private interface Call<T> {
        T run() throws Exception;
    }

    private static <T> T attempt(String what, T otherwise, Call<T> c) {
        try {
            return c.run();
        } catch (Exception e) { // SecurityException, IllegalArgumentException, RemoteException...
            Log.i(Port.TAG, "refused: " + what + ": " + e.getMessage());
            return otherwise;
        }
    }

    private static boolean attempt(String what, Call<Boolean> c) {
        return attempt(what, false, c);
    }

    public static boolean putIntSystem(ContentResolver r, String key, int v) {
        return attempt("system setting " + key, () -> Settings.System.putInt(r, key, v));
    }

    public static boolean putStringSystem(ContentResolver r, String key, String v) {
        return attempt("system setting " + key, () -> Settings.System.putString(r, key, v));
    }

    public static boolean putIntSecure(ContentResolver r, String key, int v) {
        return attempt("secure setting " + key, () -> Settings.Secure.putInt(r, key, v));
    }

    public static boolean putStringSecure(ContentResolver r, String key, String v) {
        return attempt("secure setting " + key, () -> Settings.Secure.putString(r, key, v));
    }

    public static boolean putIntGlobal(ContentResolver r, String key, int v) {
        return attempt("global setting " + key, () -> Settings.Global.putInt(r, key, v));
    }

    public static boolean putStringGlobal(ContentResolver r, String key, String v) {
        return attempt("global setting " + key, () -> Settings.Global.putString(r, key, v));
    }

    // the "...ForUser" variants: an app can only write for its own user anyway
    public static boolean putIntSystem(ContentResolver r, String key, int v, int user) {
        return putIntSystem(r, key, v);
    }

    public static boolean putStringSystem(ContentResolver r, String key, String v, int user) {
        return putStringSystem(r, key, v);
    }

    public static boolean putIntSecure(ContentResolver r, String key, int v, int user) {
        return putIntSecure(r, key, v);
    }

    public static boolean putStringSecure(ContentResolver r, String key, String v, int user) {
        return putStringSecure(r, key, v);
    }

    /** only the ROM's own apps may set these */
    public static void setProperty(String name, String value) {
        Log.i(Port.TAG, "refused: system property " + name);
    }

    /** a guarded call failed, see guard.py */
    public static void refused() {
        StackTraceElement[] at = new Throwable().getStackTrace();
        Log.i(Port.TAG, "refused or missing: " + (at.length > 1 ? at[1] : "?"));
    }

    // ---- other apps' services

    public static boolean bindService(Context c, Intent i, ServiceConnection s, int flags) {
        return attempt("bind " + i, () -> c.bindService(i, s, flags));
    }

    public static boolean bindService(Context c, Intent i, int flags, Executor e, ServiceConnection s) {
        return attempt("bind " + i, () -> c.bindService(i, flags, e, s));
    }

    public static ComponentName startService(Context c, Intent i) {
        return attempt("start " + i, null, () -> c.startService(i));
    }

    public static ComponentName startForegroundService(Context c, Intent i) {
        return attempt("start " + i, null, () -> c.startForegroundService(i));
    }

    public static boolean stopService(Context c, Intent i) {
        return attempt("stop " + i, () -> c.stopService(i));
    }

    // ---- other apps' screens

    public static void startActivity(Context c, Intent i) {
        startActivity(c, i, null);
    }

    public static void startActivity(Context c, Intent i, Bundle options) {
        attempt("open " + i, () -> {
            c.startActivity(i, options);
            return true;
        });
    }

    public static void startActivityForResult(Activity a, Intent i, int request) {
        attempt("open " + i, () -> {
            a.startActivityForResult(i, request);
            return true;
        });
    }

    // ---- broadcasts

    public static void sendBroadcast(Context c, Intent i) {
        sendBroadcast(c, i, null);
    }

    public static void sendBroadcast(Context c, Intent i, String permission) {
        attempt("broadcast " + i, () -> {
            c.sendBroadcast(i, permission);
            return true;
        });
    }

    public static Intent registerReceiver(Context c, BroadcastReceiver r, IntentFilter f) {
        return registerReceiver(c, r, f, null, null);
    }

    public static Intent registerReceiver(Context c, BroadcastReceiver r, IntentFilter f, int flags) {
        return registerReceiver(c, r, f, null, null, flags);
    }

    /** since Android 14 an ordinary app must say whether other apps may call the receiver */
    public static Intent registerReceiver(
            Context c, BroadcastReceiver r, IntentFilter f, String permission, Handler h) {
        return registerReceiver(c, r, f, permission, h, Context.RECEIVER_EXPORTED);
    }

    public static Intent registerReceiver(
            Context c, BroadcastReceiver r, IntentFilter f, String permission, Handler h, int flags) {
        boolean said = (flags & (Context.RECEIVER_EXPORTED | Context.RECEIVER_NOT_EXPORTED)) != 0;
        int all = said ? flags : flags | Context.RECEIVER_EXPORTED;
        return attempt("receive", null, () -> c.registerReceiver(r, f, permission, h, all));
    }

    // ---- other apps' data

    public static void registerContentObserver(ContentResolver r, Uri u, boolean below, ContentObserver o) {
        attempt("observe " + u, () -> {
            r.registerContentObserver(u, below, o);
            return true;
        });
    }

    /** the last argument is a user: an app can only ask for its own */
    public static void registerContentObserver(
            ContentResolver r, Uri u, boolean below, ContentObserver o, int user) {
        registerContentObserver(r, u, below, o);
    }

    public static ContentProviderClient acquireContentProviderClient(ContentResolver r, Uri u) {
        return attempt("provider " + u, null, () -> r.acquireContentProviderClient(u));
    }

    public static ContentProviderClient acquireUnstableContentProviderClient(ContentResolver r, Uri u) {
        return attempt("provider " + u, null, () -> r.acquireUnstableContentProviderClient(u));
    }

    public static ContentProviderClient acquireUnstableContentProviderClient(ContentResolver r, String n) {
        return attempt("provider " + n, null, () -> r.acquireUnstableContentProviderClient(n));
    }

    public static Bundle call(ContentResolver r, Uri u, String method, String arg, Bundle extras) {
        return attempt("call " + u, null, () -> r.call(u, method, arg, extras));
    }

    public static Bundle call(ContentResolver r, String n, String method, String arg, Bundle extras) {
        return attempt("call " + n, null, () -> r.call(n, method, arg, extras));
    }

    public static Cursor query(ContentResolver r, Uri u, String[] what, String where, String[] args, String order) {
        return attempt("query " + u, null, () -> r.query(u, what, where, args, order));
    }

    public static Cursor query(ContentResolver r, Uri u, String[] what, Bundle args, CancellationSignal s) {
        return attempt("query " + u, null, () -> r.query(u, what, args, s));
    }

    public static Uri insert(ContentResolver r, Uri u, ContentValues v) {
        return attempt("insert " + u, null, () -> r.insert(u, v));
    }

    public static int update(ContentResolver r, Uri u, ContentValues v, String where, String[] args) {
        return attempt("update " + u, 0, () -> r.update(u, v, where, args));
    }

    public static int delete(ContentResolver r, Uri u, String where, String[] args) {
        return attempt("delete " + u, 0, () -> r.delete(u, where, args));
    }
}

package dev.opluscam.port;

import android.content.Context;
import android.content.res.Resources;
import android.system.Os;
import android.system.OsConstants;
import android.util.Log;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.util.zip.ZipFile;

/** Makes OnePlus's camera feel at home in an ordinary app: its files, its name, its engine. */
public final class Port {
    static final String TAG = "OplusCamPort";
    private static final String STOCK = "com.oplus.camera";
    private static final String NAME = "dev.opluscam.app";

    private static File files;
    /** why the camera's files aren't there, in the user's words, or null */
    static volatile String failure;
    private static final long LEAST_SPACE = 50_000_000;

    private Port() {}

    // ---- files

    /**
     * Android's installer unpacks the engine's libraries and models into one folder, under names it
     * accepts. This makes the folders that the engine expects, with links to them, once per
     * installed version, and opens those folders as the file descriptors 0, 1 and 2: the libraries
     * use these in place of /odm/etc/camera, /odm/lib64 and /odm/lib/rfsa/adsp (tools/apk/native.py).
     * Android leaves all three at /dev/null.
     */
    static void prepare(String apk, String installed, String data) {
        files = new File(data, "files");
        File odm = new File(files, "odm");
        try {
            File done = new File(files, "odm.from");
            if (!installed.equals(read(done))) {
                long t = System.nanoTime();
                Files.deleteIfExists(done.toPath());
                delete(odm);
                int n = link(apk, installed);
                Files.createDirectories(new File(odm, "etc/camera/var").toPath()); // in place of /data/vendor/camera
                // in place of /data/vendor/camera_process: the user's looks (LUT), presets and watermarks, which
                // outlast an update of the app, in a folder with the number of the phone's user
                File kept = new File(files, "kept/process");
                Files.createDirectories(new File(kept, String.valueOf(Os.getuid() / 100_000)).toPath());
                Os.symlink(kept.getPath(), new File(odm, "etc/camera/var_process").getPath());
                Files.write(done.toPath(), installed.getBytes(StandardCharsets.UTF_8));
                Log.i(TAG, n + " links in " + (System.nanoTime() - t) / 1000000 + " ms");
            }
            open(new File(odm, "etc/camera"), 0);
            open(new File(odm, "lib64"), 1);
            open(new File(odm, "lib/rfsa/adsp"), 2);
        } catch (Exception e) {
            Log.e(TAG, "can't prepare the camera's files", e);
            failure = "The camera can't set up its files" + (new File(data).getUsableSpace() < LEAST_SPACE
                    ? ": the phone's storage is full. Free some space and open the camera again."
                    : ". Install the app again. (" + e + ")");
        }
    }

    /** one of the engine's files, by its path in /odm */
    static File file(String path) {
        return new File(new File(files, "odm"), path);
    }

    /** for the camera's work files, which it keeps in the shared Pictures: only the ROM's apps can do that */
    public static File workFolder(String type) {
        File folder = new File(files, type);
        folder.mkdirs();
        return folder;
    }

    private static String read(File f) throws IOException {
        try {
            return new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8);
        } catch (NoSuchFileException e) {
            return "";
        }
    }

    /** the list in the APK: installed name, tab, path that the engine expects */
    private static int link(String apk, String installed) throws Exception {
        int n = 0;
        String folder = "";
        try (ZipFile z = new ZipFile(apk);
                InputStream in = z.getInputStream(z.getEntry("assets/port_files"));
                BufferedReader lines = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            for (String line; (line = lines.readLine()) != null; n++) {
                int tab = line.indexOf('\t');
                File link = new File(files, line.substring(tab + 1));
                if (!folder.equals(link.getParent())) { // the list is sorted
                    folder = link.getParent();
                    Files.createDirectories(link.getParentFile().toPath());
                }
                Os.symlink(installed + "/" + line.substring(0, tab), link.getPath());
            }
        }
        return n;
    }

    private static void delete(File f) throws IOException {
        if (!Files.isSymbolicLink(f.toPath())) {
            File[] list = f.listFiles();
            if (list != null) {
                for (File c : list) {
                    delete(c);
                }
            }
        }
        Files.deleteIfExists(f.toPath());
    }

    private static void open(File folder, int number) throws Exception {
        FileDescriptor dir = Os.open(folder.getPath(), OsConstants.O_RDONLY | OsConstants.O_CLOEXEC, 0);
        Os.dup2(dir, number);
        Os.close(dir);
    }

    // ---- name

    /** the name that the SDK's settings and the camera service know */
    public static String sdkPackageName(Context c) {
        String name = c.getPackageName();
        return NAME.equals(name) ? STOCK : name;
    }

    public static boolean samePackage(String a, Object b) {
        return a.equals(b) || (isCamera(a) && isCamera(b));
    }

    private static boolean isCamera(Object name) {
        return STOCK.equals(name) || NAME.equals(name);
    }

    /** the resources still belong to the stock name */
    public static int identifier(Resources r, String name, String type, String owner) {
        return r.getIdentifier(name, type, NAME.equals(owner) ? STOCK : owner);
    }
}

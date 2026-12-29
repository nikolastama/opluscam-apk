package dev.opluscam.port;

import android.hardware.camera2.CaptureResult;
import android.util.Log;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.Set;
import java.util.concurrent.ConcurrentSkipListSet;

/**
 * The values of a frame, with those that only OnePlus's driver has.
 *
 * Android throws when it is asked for a value that the driver doesn't know. Drivers of other versions may lack
 * some. Each is therefore asked for by itself, so that one that is missing takes no other with it.
 */
final class Values {
    private static final Set<String> MISSING = new ConcurrentSkipListSet<>();

    private Values() {}

    /** null if there is none in this frame, or if the driver doesn't know it */
    static <T> T get(CaptureResult frame, CaptureResult.Key<T> key) {
        try {
            return frame.get(key);
        } catch (IllegalArgumentException e) {
            missing(key, e);
            return null;
        }
    }

    /** the frame's own table of values, for set() */
    static Object of(CaptureResult frame) throws ReflectiveOperationException {
        return CaptureResult.class.getMethod("getNativeMetadata").invoke(frame);
    }

    static <T> void set(Object values, CaptureResult.Key<T> key, T value) throws ReflectiveOperationException {
        Method set = values.getClass().getMethod("set", CaptureResult.Key.class, Object.class);
        try {
            set.invoke(values, key, value);
        } catch (InvocationTargetException e) {
            missing(key, e.getCause());
        }
    }

    private static void missing(CaptureResult.Key<?> key, Throwable why) {
        if (MISSING.add(key.getName())) {
            Log.w(Port.TAG, "the driver doesn't know " + key.getName() + ": " + why);
        }
    }

    /** names of the values that were asked for in vain */
    static Set<String> missing() {
        return MISSING;
    }
}

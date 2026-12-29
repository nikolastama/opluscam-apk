package dev.opluscam.port;

import android.util.Log;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import sun.misc.Unsafe;

/**
 * Lets the camera call the few framework methods that Android offers only to system apps, such as
 * CaptureResult.getNativeMetadata(). Android has a switch for it (VMRuntime.setHiddenApiExemptions)
 * but hides that too, so it is found by walking the class's method table.
 *
 * <p>Layouts checked against the Android 17 runtime of ColorOS 11.C.86: java.lang.Class has eight
 * references, then the longs "fields" and "methods" ("iFields", "methods", "sFields" before).
 */
final class HiddenApi {
    static class Probe {
        static void a() {}

        static void b() {}
    }

    static class Stub {
        static Object call(Object... args) {
            throw new IllegalStateException();
        }
    }

    /** same fields as java.lang.reflect.AccessibleObject and Executable, so the same offsets */
    @SuppressWarnings("unused")
    static class AccessibleObject {
        boolean override;
    }

    @SuppressWarnings("unused")
    static class Executable extends AccessibleObject {
        Class<?> declaringClass;
        Class<?> declaringClassOfOverriddenMethod;
        Object[] parameters;
        long artMethod;
        int accessFlags;
        int dexMethodIndex;
        boolean hasRealParameterData;
    }

    /** object header (8), eight references (32), "fields" (8) */
    private static final long CLASS_METHODS = 48;

    private static Unsafe unsafe;
    private static long artMethod;
    private static long methodSize;

    static boolean unlocked;

    private HiddenApi() {}

    static boolean unlock() {
        try {
            Field f = Unsafe.class.getDeclaredField("theUnsafe");
            f.setAccessible(true);
            unsafe = (Unsafe) f.get(null);
            artMethod = unsafe.objectFieldOffset(Executable.class.getDeclaredField("artMethod"));
            long a = unsafe.getLong(Probe.class.getDeclaredMethod("a"), artMethod);
            long b = unsafe.getLong(Probe.class.getDeclaredMethod("b"), artMethod);
            methodSize = b - a;
            // the layout must describe our own class before it is used on another one
            long table = unsafe.getLong(Probe.class, CLASS_METHODS);
            if (methodSize < 16 || methodSize > 128 || a <= table || a - table > 8 + 4 * methodSize) {
                Log.w(Port.TAG, "hidden API: unknown runtime layout, size " + methodSize);
                return false;
            }
            Class<?> vm = Class.forName("dalvik.system.VMRuntime");
            Object runtime = call(vm, null, "getRuntime");
            call(vm, runtime, "setHiddenApiExemptions", (Object) new String[] {"L"});
            unlocked = true;
            return true;
        } catch (Throwable t) {
            Log.w(Port.TAG, "hidden API: not unlocked", t);
            return false;
        }
    }

    private static Object call(Class<?> c, Object self, String name, Object... args) throws Exception {
        c.getDeclaredMethods(); // links the class, so its method table is there
        long table = unsafe.getLong(c, CLASS_METHODS);
        int n = unsafe.getInt(table);
        Method stub = Stub.class.getDeclaredMethod("call", Object[].class);
        stub.setAccessible(true);
        for (int i = 0; i < n; i++) {
            unsafe.putLong(stub, artMethod, table + 8 + i * methodSize);
            if (stub.getName().equals(name)) {
                return stub.invoke(self, args);
            }
        }
        throw new NoSuchMethodException(c + "." + name);
    }
}

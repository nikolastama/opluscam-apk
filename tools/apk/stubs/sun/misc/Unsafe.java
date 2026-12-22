package sun.misc;

/** Compile-time stand-in; the real class is part of Android and isn't in android.jar. */
public final class Unsafe {
    public native long objectFieldOffset(java.lang.reflect.Field f);

    public native long getLong(Object o, long offset);

    public native void putLong(Object o, long offset, long value);

    public native long getLong(long address);

    public native int getInt(long address);
}

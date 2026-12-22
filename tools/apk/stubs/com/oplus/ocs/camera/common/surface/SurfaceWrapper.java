package com.oplus.ocs.camera.common.surface;

import android.util.Size;

/** Compile-time stand-in; the real class is in the camera SDK. */
public class SurfaceWrapper {
    public native String getCameraType();

    public native int getFormat();

    public native Size getHalSurfaceSize();

    public native int getMaxImageNumber();

    public native String getSurfaceUsage();

    public native void setHalSurfaceSize(Size size);
}

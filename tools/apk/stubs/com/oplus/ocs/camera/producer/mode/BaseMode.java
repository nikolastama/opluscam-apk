package com.oplus.ocs.camera.producer.mode;

/** Compile-time stand-in; the real class is in the camera SDK. */
public abstract class BaseMode {
    public native int getSurfaceFormatBySurfaceType(String type, String camera, String feature);
}

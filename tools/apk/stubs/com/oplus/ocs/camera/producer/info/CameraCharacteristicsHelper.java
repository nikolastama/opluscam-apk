package com.oplus.ocs.camera.producer.info;

import android.hardware.camera2.CameraCharacteristics;

/** Compile-time stand-in; the real class is in the camera SDK. */
public class CameraCharacteristicsHelper {
    public static native CameraCharacteristicsWrapper getCameraCharacteristicsWrapper(String cameraType);

    public static native CameraCharacteristics getCameraInfo(int cameraId);
}

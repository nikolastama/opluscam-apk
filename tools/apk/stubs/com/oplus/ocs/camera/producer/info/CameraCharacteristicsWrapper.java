package com.oplus.ocs.camera.producer.info;

import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.params.StreamConfigurationMap;

/** Compile-time stand-in; the real class is in the camera SDK. */
public class CameraCharacteristicsWrapper {
    public native CameraCharacteristics get();

    public native StreamConfigurationMap getStreamConfigurationMap();
}

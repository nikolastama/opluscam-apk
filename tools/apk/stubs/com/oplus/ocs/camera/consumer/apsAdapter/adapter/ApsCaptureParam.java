package com.oplus.ocs.camera.consumer.apsAdapter.adapter;

import android.hardware.camera2.CameraMetadata;

/** compile-time stand-in; the real class is in OnePlus's camera SDK */
public class ApsCaptureParam {
    public ApsResult.ImageBuffer getImageBuffer() {
        throw new UnsupportedOperationException();
    }

    public CameraMetadata getLogicMeta() {
        throw new UnsupportedOperationException();
    }

    public CameraMetadata getPhysicMeta() {
        throw new UnsupportedOperationException();
    }
}

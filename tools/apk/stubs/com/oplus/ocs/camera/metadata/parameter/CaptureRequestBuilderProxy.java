package com.oplus.ocs.camera.metadata.parameter;

import android.hardware.camera2.CaptureRequest;

/** only for the compiler, the app has the real one */
public class CaptureRequestBuilderProxy {
    public boolean setParameter(CaptureRequest.Key<?> key, Object value) {
        throw new UnsupportedOperationException();
    }

    public <T> T getParameter(CaptureRequest.Key<T> key) {
        throw new UnsupportedOperationException();
    }
}

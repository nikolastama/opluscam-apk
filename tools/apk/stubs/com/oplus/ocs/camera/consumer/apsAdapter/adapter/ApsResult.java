package com.oplus.ocs.camera.consumer.apsAdapter.adapter;

import android.media.Image;

/** compile-time stand-in; the real class is in OnePlus's camera SDK */
public class ApsResult {
    public static class ImageBuffer {
        public final Image getImage() {
            throw new UnsupportedOperationException();
        }
    }
}

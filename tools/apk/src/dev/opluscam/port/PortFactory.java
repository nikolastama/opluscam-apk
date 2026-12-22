package dev.opluscam.port;

import android.content.pm.ApplicationInfo;
import android.util.Log;
import androidx.core.app.CoreComponentFactory;

/** Runs before any of the camera's code, in every process of the app. */
public class PortFactory extends CoreComponentFactory {
    @Override
    public ClassLoader instantiateClassLoader(ClassLoader cl, ApplicationInfo info) {
        if (!HiddenApi.unlock()) {
            Log.e(Port.TAG, "framework access is still limited");
        }
        Port.prepare(info.sourceDir, info.nativeLibraryDir, info.dataDir);
        return super.instantiateClassLoader(cl, info);
    }
}

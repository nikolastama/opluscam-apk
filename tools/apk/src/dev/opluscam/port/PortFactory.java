package dev.opluscam.port;

import android.app.Activity;
import android.app.AppComponentFactory;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.util.Log;

/**
 * Runs before any of the camera's code, in every process of the app. It takes the place of the camera's
 * CoreComponentFactory, whose methods are final and do nothing more than Android's.
 */
public class PortFactory extends AppComponentFactory {
    @Override
    public ClassLoader instantiateClassLoader(ClassLoader cl, ApplicationInfo info) {
        if (!HiddenApi.unlock()) {
            Log.e(Port.TAG, "framework access is still limited");
        }
        Port.prepare(info.sourceDir, info.nativeLibraryDir, info.dataDir);
        return super.instantiateClassLoader(cl, info);
    }

    @Override
    public Activity instantiateActivity(ClassLoader cl, String name, Intent intent)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        if (name.startsWith("com.oplus.camera.")) {
            if (Check.problem() != null) {
                return new Check.Notice();
            }
            if (Check.mustAsk()) {
                return new Check.Ask();
            }
        }
        return super.instantiateActivity(cl, name, intent);
    }
}

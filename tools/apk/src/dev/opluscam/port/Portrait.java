package dev.opluscam.port;

import com.oplus.ocs.camera.common.util.CameraRequestTag;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Map;

/**
 * Portrait with one lens for the rear cameras.
 *
 * <p>OnePlus's rear Portrait measures depth with two lenses. For that the engine needs calibration
 * data in each frame, which the driver sends only to apps it trusts. The front camera has one lens:
 * there the engine finds the person and the depth in the picture itself. The rear cameras can use
 * the same steps.
 */
public final class Portrait {
    private static final int REAR = 0;
    private static final int FRONT = 1;

    private static final String ONE_LENS_STEP = "aps_algo_single_portrait";

    private Portrait() {}

    /** The plan of a photo in Portrait: the engine leaves out the depth step for the rear cameras. */
    static void plan(Map<String, String> plan, String prefix) {
        plan.computeIfPresent(prefix + "algolist", (k, steps) -> withDepthStep(steps));
    }

    static String withDepthStep(String steps) {
        if (steps.contains(ONE_LENS_STEP)) {
            return steps;
        }
        return steps.isEmpty() ? ONE_LENS_STEP : ONE_LENS_STEP + "," + steps;
    }

    /** Gives the rear cameras the engine steps that OnePlus set for the front camera. */
    public static void useOneLens(JSONObject config) throws JSONException {
        for (String list : new String[] {"aps_capture_configs", "aps_preview_configs"}) {
            JSONArray modes = config.getJSONArray(list);
            for (int i = 0; i < modes.length(); i++) {
                if ("portrait".equals(modes.getJSONObject(i).getString("mode"))) {
                    useOneLens(modes.getJSONObject(i).getJSONArray("entity"));
                }
            }
        }
    }

    private static void useOneLens(JSONArray cameras) throws JSONException {
        int rear = indexOf(cameras, REAR);
        int front = indexOf(cameras, FRONT);
        if (rear < 0 || front < 0) {
            return;
        }
        JSONObject steps = new JSONObject(cameras.getJSONObject(front).toString());
        cameras.put(rear, steps.put("id", REAR));
    }

    /** The settings of a frame in Portrait, both preview and photo. */
    public static void request(CameraRequestTag tag) {
        tag.mRTBEnable = false;
        if (tag.mSingleBlurAlgoName == null) {
            tag.mSingleBlurAlgoName = ONE_LENS_STEP;
        }
    }

    private static int indexOf(JSONArray cameras, int id) throws JSONException {
        for (int i = 0; i < cameras.length(); i++) {
            if (cameras.getJSONObject(i).getInt("id") == id) {
                return i;
            }
        }
        return -1;
    }
}

package dev.opluscam.port;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What OnePlus's camera appends to a photo's file for the gallery: blocks of data, a JSON list of them, and the
 * size of that list at the very end. A block's offset counts from the start of the list, backwards.
 */
final class Extras {
    private static final byte[] MARK = "\0jxrs".getBytes(StandardCharsets.ISO_8859_1);
    private static final int TAIL = MARK.length + 4;

    private Extras() {}

    /** the same file without the blocks whose names begin like this */
    static byte[] without(byte[] file, String name) {
        try {
            int size = file.length < TAIL ? 0 : ByteBuffer.wrap(file).order(ByteOrder.LITTLE_ENDIAN).getInt(file.length - 4);
            int list = file.length - size;
            if (size <= TAIL || list < 0 || file[list] != '[') {
                return file;
            }
            JSONArray blocks = new JSONArray(new String(file, list, size - TAIL, StandardCharsets.UTF_8));
            List<JSONObject> stay = new ArrayList<>();
            List<int[]> gone = new ArrayList<>();  // offset and length
            for (int i = 0; i < blocks.length(); i++) {
                JSONObject b = blocks.getJSONObject(i);
                if (b.getString("name").startsWith(name)) {
                    gone.add(new int[] {b.getInt("offset"), b.getInt("length")});
                } else {
                    stay.add(b);
                }
            }
            if (gone.isEmpty()) {
                return file;
            }
            // from the end to the start, so that the other offsets still count
            gone.sort((a, b) -> a[0] - b[0]);
            JSONArray rest = new JSONArray();
            for (JSONObject b : stay) {
                int offset = b.getInt("offset");
                int nearer = offset;
                for (int[] g : gone) {
                    nearer -= g[0] < offset ? g[1] : 0;
                }
                rest.put(b.put("offset", nearer));
            }
            byte[] text = rest.toString().getBytes(StandardCharsets.UTF_8);
            ByteBuffer out = ByteBuffer.allocate(file.length + text.length).order(ByteOrder.LITTLE_ENDIAN);
            int from = 0;
            for (int i = gone.size() - 1; i >= 0; i--) {
                int start = list - gone.get(i)[0];
                out.put(file, from, start - from);
                from = start + gone.get(i)[1];
            }
            out.put(file, from, list - from).put(text).put(MARK).putInt(text.length + TAIL);
            byte[] result = new byte[out.position()];
            out.rewind();
            out.get(result);
            return result;
        } catch (JSONException | RuntimeException e) {
            return file;
        }
    }
}

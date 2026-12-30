package dev.opluscam.port;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * What the probe is asked to do, one line each (README.md in lab/ has the whole list):
 *
 *   r.NAME=8          a request value; several with commas; i: (the default), b:, l: or f: before them is their type
 *   r.NAME[0]=8       only this element, the others stay as the camera has them
 *   p.KEY=50          an entry of the engine's plan for a photo
 *   auto_exposure=1   photo frames are exposed by the driver, not by hand
 */
final class ProbeFile {
    /** index: -1 for the whole value */
    record Tag(String name, int index, char type, String[] values) {
        /** the value for the request, as an array; null if there must be a present one and it is missing or too short */
        Object apply(Object present) {
            if (index < 0) {
                Object all = array(type, values.length);
                for (int i = 0; i < values.length; i++) {
                    put(all, i, values[i]);
                }
                return all;
            }
            if (present == null || java.lang.reflect.Array.getLength(present) <= index) {
                return null;
            }
            int n = java.lang.reflect.Array.getLength(present);
            Object changed = array(type, n);
            System.arraycopy(present, 0, changed, 0, n);
            put(changed, index, values[0]);
            return changed;
        }

        Class<?> kind() {
            return array(type, 0).getClass();
        }
    }

    final List<Tag> tags = new ArrayList<>();
    final Map<String, String> plan = new LinkedHashMap<>();
    /** lines that make no sense: a typing error must not look like a refusal by the driver */
    final List<String> wrong = new ArrayList<>();
    boolean autoExposure;

    ProbeFile(List<String> lines) {
        for (String line : lines) {
            String text = line.trim();
            if (!text.isEmpty() && !text.startsWith("#")) {
                try {
                    read(text);
                } catch (IllegalArgumentException e) {
                    wrong.add(text + " (" + e.getMessage() + ")");
                }
            }
        }
    }

    private void read(String text) {
        int equals = text.indexOf('=');
        if (equals < 0) {
            throw new IllegalArgumentException("no =");
        }
        String name = text.substring(0, equals).trim();
        String value = text.substring(equals + 1).trim();
        if (name.equals("auto_exposure")) {
            if (!value.equals("0") && !value.equals("1")) {
                throw new IllegalArgumentException("0 or 1");
            }
            autoExposure = value.equals("1");
        } else if (name.startsWith("p.") && name.length() > 2) {
            plan.put(name.substring(2), value);
        } else if (name.startsWith("r.") && name.length() > 2) {
            tags.add(tag(name.substring(2), value));
        } else {
            throw new IllegalArgumentException("unknown");
        }
    }

    private static Tag tag(String name, String value) {
        char type = 'i';
        if (value.length() > 1 && value.charAt(1) == ':') {
            type = value.charAt(0);
            value = value.substring(2);
        }
        int index = -1;
        int bracket = name.indexOf('[');
        if (bracket >= 0) {
            if (!name.endsWith("]")) {
                throw new IllegalArgumentException("no ]");
            }
            index = Integer.parseInt(name.substring(bracket + 1, name.length() - 1));
            name = name.substring(0, bracket);
            if (index < 0) {
                throw new IllegalArgumentException("index");
            }
        }
        String[] values = value.split(",", -1);
        for (int i = 0; i < values.length; i++) {
            values[i] = values[i].trim();
        }
        if (index >= 0 && values.length != 1) {
            throw new IllegalArgumentException("one value for one element");
        }
        Tag tag = new Tag(name, index, type, values);
        // numbers that can't be read show up now
        Object test = array(type, 1);
        for (String one : values) {
            put(test, 0, one);
        }
        return tag;
    }

    private static Object array(char type, int length) {
        return switch (type) {
            case 'i' -> new int[length];
            case 'b' -> new byte[length];
            case 'l' -> new long[length];
            case 'f' -> new float[length];
            default -> throw new IllegalArgumentException("type " + type);
        };
    }

    private static void put(Object array, int i, String value) {
        if (array instanceof int[] a) {
            a[i] = Integer.parseInt(value);
        } else if (array instanceof byte[] a) {
            a[i] = Byte.parseByte(value);
        } else if (array instanceof long[] a) {
            a[i] = Long.parseLong(value);
        } else {
            ((float[]) array)[i] = Float.parseFloat(value);
        }
    }

    /** a value for the log; of long ones only how much of them is filled */
    static String show(Object value) {
        if (value == null || !value.getClass().isArray()) {
            return String.valueOf(value);
        }
        int n = java.lang.reflect.Array.getLength(value);
        StringBuilder text = new StringBuilder("[");
        for (int i = 0; i < Math.min(n, 32); i++) {
            text.append(i == 0 ? "" : ",").append(java.lang.reflect.Array.get(value, i));
        }
        return n <= 32 ? text.append(']').toString() : n + " values, " + (positive(value) ? "filled" : "nothing above 0");
    }

    /** whether any number in it is above 0 (-1 stands for "none"); in bytes, any but 0 */
    static boolean positive(Object value) {
        if (value == null) {
            return false;
        }
        if (!value.getClass().isArray()) {
            return value instanceof Number n && n.doubleValue() > 0;
        }
        for (int i = 0; i < java.lang.reflect.Array.getLength(value); i++) {
            Object one = java.lang.reflect.Array.get(value, i);
            if (one instanceof Byte b ? b != 0 : one instanceof Number n && n.doubleValue() > 0) {
                return true;
            }
        }
        return false;
    }

    /** values in which the driver says that it takes two exposures, unless the probe wrote them itself */
    boolean proof(String name, Object value) {
        String lower = name.toLowerCase(java.util.Locale.ROOT);
        return (lower.contains("aec.dol.state") || lower.contains("dolexposureinfo")) && positive(value)
                && tags.stream().noneMatch(tag -> tag.name.equals(name));
    }
}

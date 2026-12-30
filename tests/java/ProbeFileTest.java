package dev.opluscam.port;

import java.util.Arrays;
import java.util.List;

/** What the lab probe reads from its file. Run by test_java.py. */
final class ProbeFileTest {
    private static void check(boolean right, String what) {
        if (!right) {
            throw new AssertionError(what);
        }
    }

    public static void main(String[] args) {
        ProbeFile f = new ProbeFile(List.of("# note", "", "r.a.mode=8", " r.a.list[0] = 8 ", "r.a.bytes=b:1, 2", "p.feature_type=50",
                "auto_exposure=1"));
        check(f.wrong.isEmpty() && f.autoExposure && f.plan.get("feature_type").equals("50"), "lines " + f.wrong);
        check(Arrays.equals((int[]) f.tags.get(0).apply(null), new int[] {8}), "one value");
        ProbeFile.Tag element = f.tags.get(1);
        int[] present = {0, -1, -1, 2};
        check(Arrays.equals((int[]) element.apply(present), new int[] {8, -1, -1, 2}) && present[0] == 0, "one element");
        check(element.apply(null) == null && element.apply(new int[0]) == null, "no such element");
        check(Arrays.equals((byte[]) f.tags.get(2).apply(null), new byte[] {1, 2}), "bytes");

        List<String> bad = List.of("mode=8", "r.a", "r.a=x", "r.a=q:1", "r.a[0]=1,2", "r.a[=1", "r.a=8,", "auto_exposure=yes");
        f = new ProbeFile(bad);
        check(f.wrong.size() == bad.size() && f.tags.isEmpty(), "wrong lines " + f.wrong);

        f = new ProbeFile(List.of("r.com.oplus.aec.dol.state=1"));
        check(!f.proof("com.oplus.aec.dol.state", new int[] {1}), "an echo is no proof");
        check(f.proof("com.oplus.aec.dol.states", new int[] {1, 0, 0, 0}), "a state");
        check(!f.proof("com.oplus.aec.dol.states", new int[] {0, 0, -1, 0}), "no states");
        check(!f.proof("com.oplus.sensor.mode", new int[] {8}), "the sensor mode may be an echo");
        check(!f.proof("x.DolExposureInfoV2", new byte[200]) , "empty");
        byte[] info = new byte[200];
        info[7] = -5;
        check(f.proof("x.DolExposureInfoV2", info), "filled");
    }
}

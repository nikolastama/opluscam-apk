package dev.opluscam.port;

/** The exposure of raw frames against the stock camera's own choices, read from its photos. Run by test_java.py. */
final class ExposureTest {
    private static final double MS = 1e6;
    private static final double STILL = 0.005;

    private static void check(boolean right, String what) {
        if (!right) {
            throw new AssertionError(what);
        }
    }

    private static double[] photo(double light, double usual, float focal, double turning, boolean moving) {
        Exposure.Limit limit = Exposure.limit(focal, false, false, moving);
        long time = Math.round(usual * MS);
        long longer = Exposure.longer(light * MS, time, turning, limit);
        long[] e = Exposure.frame(light * MS, Math.max(longer, time), time, Integer.MAX_VALUE);
        check(Math.abs(e[0] * (double) e[1] / (light * MS) - 1) < 0.01, "the light changed: " + light);
        return new double[] {e[0] / MS, e[1]};
    }

    /** light in ms times sensitivity, the preview's time, the lens; how long the stock camera exposed */
    private static final double[][] STOCK = {
        {113_000, 16.66, 5.59, 33.3}, {142_000, 16.66, 5.59, 41.7}, {250_000, 16.66, 5.59, 58.8},
        {283_000, 16.66, 5.59, 66.7}, {95_000, 33.33, 2.31, 111.1}, {152_000, 33.33, 2.31, 111.1},
        {78_000, 33.33, 2.31, 90.9}, {684_000, 33.33, 12.19, 100}, {57_000, 33.33, 3.23, 33.3},
    };

    public static void main(String[] args) {
        for (double[] s : STOCK) {
            double time = photo(s[0], s[1], (float) s[2], STILL, false)[0];
            check(time > s[3] * 0.85 && time < s[3] * 1.2, "light " + s[0] + ": " + time + " ms, stock " + s[3]);
        }
        check(photo(500_000, 16.66, 5.59f, 0.3, false)[0] < 17, "a shaking hand keeps the short time");
        check(photo(120_000, 33.33, 2.31f, 0.03, false)[0] <= 50.1, "the ultrawide has no stabiliser");
        check(photo(500_000, 16.66, 5.59f, STILL, true)[0] < 34, "moving things keep short times");
        check(photo(10_000, 10, 5.59f, STILL, false)[0] < 10.1, "bright light keeps the driver's time");
        check(photo(800, 10, 5.59f, STILL, false)[1] >= 100, "no sensitivity below the sensor's lowest");

        // times fit the flicker of lamps: 60 and 50 Hz
        for (double usual : new double[] {16.66, 24.998, 33.33}) {
            check(Math.abs(Exposure.step((long) (usual * MS)) / MS - 25.0 / 3) < 1e-6, "60 Hz " + usual);
        }
        for (double usual : new double[] {10, 20, 40}) {
            check(Math.abs(Exposure.step((long) (usual * MS)) / MS - 10) < 1e-6, "50 Hz " + usual);
        }
        check(Exposure.step(4_000_000) == 4_000_000, "a short time has no step but itself");

        // at its limit the preview's sensitivity is the highest there is
        long[] dark = Exposure.frame(Exposure.atLimit(16.66 * MS * 6400 * 1.48), 67_000_000, 16_660_000, 6400);
        check(dark[0] > 66 * MS && dark[1] < 6400, "dark: " + dark[0] + " " + dark[1]);
        // darker frames keep their distance to the normal ones, also when these can't get all the light they should
        for (int step : new int[] {-6, -12, -19}) {
            for (double light : new double[] {50_000 * MS, 1e6 * MS}) {
                long[] normal = Exposure.frame(light, 33_000_000, 16_660_000, 6400, 0);
                long[] darker = Exposure.frame(light, 33_000_000, 16_660_000, 6400, step);
                double steps = 6 * Math.log((double) darker[0] * darker[1] / ((double) normal[0] * normal[1])) / Math.log(2);
                check(Math.abs(steps - step) < 0.1, "a frame darker by " + step + " got " + steps);
            }
        }
        // photos that the driver develops keep the limits that were tried on the phone
        check(Exposure.longer(16.66 * MS * 6400, 16_660_000, 0.01, Exposure.byDriver(false)) == 33_320_000, "Hi-Res");
        check(Exposure.longer(16.66 * MS * 16000, 16_660_000, 0.01, Exposure.byDriver(true)) == 160_000_000, "Night");
        check(Exposure.frame(1e6 * MS, 16_660_000, 16_660_000, 6400)[1] == 6400, "never above the limit");
    }
}

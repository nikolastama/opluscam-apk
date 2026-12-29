package dev.opluscam.port;

/**
 * How long a raw frame is exposed, and how sensitive the sensor is then. Only numbers, so that it can be tested
 * without a phone (tests/ExposureTest.java).
 *
 * A longer frame has less noise, but hands shake and people move. How much that costs was not measured: all
 * photos so far were of things that stand still. So each lens gets the times that OnePlus's camera chose with
 * it, read from its photos: frames become longer only when the sensitivity would pass a limit, and never longer
 * than `longest`, apart from the rounding to the flicker of lamps. `turn` is an estimate.
 */
final class Exposure {
    /** 1.3: at its limit the preview may be darker than the scene deserves */
    private static final double AT_LIMIT = 1.3;
    private static final int LOWEST_SENSITIVITY = 100;
    private static final long MS = 1_000_000;
    /** exposure compensation counts in sixths */
    private static final double STEPS = 6;

    /**
     * longest: a frame in ns; sensitivity: up to here a frame needn't be longer; turn: how far the phone may turn
     * during a frame at 1x, in radians, which is more where the lens is stabilised
     */
    record Limit(long longest, int sensitivity, double turn) {}

    private static final double STEADY = 0.005;
    private static final double LOOSE = 0.0015;
    private static final Limit ULTRAWIDE = new Limit(111 * MS, 850, LOOSE);
    private static final Limit FRONT = new Limit(42 * MS, 3400, LOOSE);
    private static final Limit MAIN = new Limit(67 * MS, 3400, STEADY);
    private static final Limit TELE = new Limit(100 * MS, 3400, STEADY);
    /** things that move: as short as the sensitivity allows */
    private static final long MOVING = 34 * MS;
    /** equal frames, which the engine brightens itself: they must not lose bright parts */
    private static final Limit ALIKE = new Limit(50 * MS, 800, STEADY);
    /** Night: people hold the phone still */
    private static final Limit NIGHT = new Limit(110 * MS, 800, STEADY);
    /** photos that the driver develops: it merges fewer frames */
    private static final Limit BY_DRIVER = new Limit(80 * MS, 3200, 0.008);
    private static final Limit NIGHT_BY_DRIVER = new Limit(160 * MS, 1600, 0.008);

    private Exposure() {}

    /** `focal`: the lens in mm, 0 if unknown */
    static Limit limit(float focal, boolean night, boolean alike, boolean moving) {
        Limit lens = focal <= 0 ? MAIN : focal < 2.8f ? ULTRAWIDE : focal < 4 ? FRONT : focal < 9 ? MAIN : TELE;
        if (moving) {
            return new Limit(Math.min(MOVING, lens.longest), 3400, lens.turn);
        }
        if (alike) {
            return new Limit(ALIKE.longest, ALIKE.sensitivity, lens.turn);
        }
        return night ? new Limit(NIGHT.longest, NIGHT.sensitivity, lens.turn) : lens;
    }

    static Limit byDriver(boolean night) {
        return night ? NIGHT_BY_DRIVER : BY_DRIVER;
    }

    /**
     * The time in ns for a frame of this light (time times sensitivity), 0 if the preview's is long enough.
     * `turning`: how fast the phone turns, in radians per second, times the zoom.
     */
    static long longer(double light, long usual, double turning, Limit limit) {
        double longest = Math.min(limit.longest, limit.turn / Math.max(turning, 1e-3) * 1e9);
        double wanted = Math.min(longest, light / limit.sensitivity);
        return wanted > usual * 1.2 ? (long) wanted : 0;
    }

    /** the light of a frame when the preview has reached its limit */
    static double atLimit(double light) {
        return light * AT_LIMIT;
    }

    /**
     * {time in ns, sensitivity} that give this light. `usual` is the preview's time, `most` the highest
     * sensitivity. A low one has the least noise, so the time is as long as `longest` allows.
     */
    static long[] frame(double light, long longest, long usual, int most) {
        double time = Math.min(longest, light / LOWEST_SENSITIVITY);
        double step = step(usual);
        if (step > 0 && time > step) {
            double near = Math.rint(time / step) * step;
            time = near > light / LOWEST_SENSITIVITY ? near - step : near;
        }
        return new long[] {Math.round(time), Math.min(most, Math.round(light / time))};
    }

    /**
     * The same for a frame of a series that is darker by so many steps of a sixth of an exposure value. It counts from
     * what the normal frames really get: these may lack light when the sensitivity has reached its limit, and the
     * engine relies on the difference.
     */
    static long[] frame(double light, long longest, long usual, int most, int darker) {
        long[] normal = frame(light, longest, usual, most);
        return darker == 0 ? normal
                : frame((double) normal[0] * normal[1] * Math.pow(2, darker / STEPS), longest, usual, most);
    }

    /**
     * Lamps flicker 100 or 120 times a second. The driver fits the preview's time to that, so it is a multiple of
     * 10 or of 8.33 ms, and so should ours be. Otherwise some frames would have bands.
     */
    static double step(long usual) {
        for (double flicker : new double[] {1e9 / 120, 1e9 / 100}) {
            double times = usual / flicker;
            if (times > 0.9 && Math.abs(times - Math.rint(times)) < 0.01 * times) {
                return flicker;
            }
        }
        return usual;
    }
}

// The port's image processor, on the GPU.
// Sizes: `in` width, height, row length, bits (raw only); `out` width, height, row length, 1 if Cr comes before Cb.
// `part`: left, top, width and height of the part of the input that fills the output.

#define NOISE 3.0f    // of 1023: differences like this are not made stronger
#define EVEN 2.0f     // of 1023: a neighbourhood that varies by this much or less is smoothed
#define EVEN_COLOUR 1.0f  // the same for colour differences
#define COARSE 8      // so many pixels of the picture in each direction are one of the coarse one

/** Catmull-Rom: weights of the pixels before, at, after and two after a place `t` of the way between two pixels */
inline float4 cubic(float t) {
    float t2 = t * t, t3 = t2 * t;
    return (float4)(-0.5f * t3 + t2 - 0.5f * t, 1.5f * t3 - 2.5f * t2 + 1, -1.5f * t3 + 2 * t2 + 0.5f * t, 0.5f * (t3 - t2));
}

/** brightness in the size of the output, 0 to 65472 like the input */
kernel void resize(global const ushort* luma, global ushort* wide, int4 in, int4 part, int4 out) {
    int2 p = (int2)(get_global_id(0), get_global_id(1));
    float2 from = convert_float2(part.xy) + (convert_float2(p) + 0.5f) * convert_float2(part.zw) / convert_float2(out.xy) - 0.5f;
    int2 base = convert_int2(floor(from));
    float4 wx = cubic(from.x - base.x), wy = cubic(from.y - base.y);
    int4 x = clamp((int4)(base.x - 1, base.x, base.x + 1, base.x + 2), 0, in.x - 1);
    int4 y = clamp((int4)(base.y - 1, base.y, base.y + 1, base.y + 2), 0, in.y - 1) * in.z;
#define ROW(o) dot(wx, (float4)(luma[(o) + x.x], luma[(o) + x.y], luma[(o) + x.z], luma[(o) + x.w]))
    float v = dot(wy, (float4)(ROW(y.x), ROW(y.y), ROW(y.z), ROW(y.w)));
#undef ROW
    wide[p.y * out.x + p.x] = convert_ushort_sat_rte(v);
}

/** 10 bits -> 8 bits without steps in even areas: a fixed fine pattern decides about the rest */
inline uchar eight_bits(float v, int2 p) {
    float rest = 0.06711056f * p.x + 0.00583715f * p.y;
    rest = 52.9829189f * (rest - floor(rest));
    rest -= floor(rest);
    return convert_uchar_sat(floor(v * (1 / 256.0f) + rest));
}

/** the colour differences for every second pixel and line of the output */
kernel void resize_chroma(global const ushort* chroma, global ushort* tint, int4 in, int4 part, int4 out) {
    int2 p = (int2)(get_global_id(0), get_global_id(1));
    float2 from = (convert_float2(part.xy) + (convert_float2(p) * 2 + 1) * convert_float2(part.zw) / convert_float2(out.xy)) / 2 - 0.5f;
    int2 a = convert_int2(floor(from));
    float2 t = from - convert_float2(a);
    int2 last = in.xy / 2 - 1, b = clamp(a + 1, 0, last);
    a = clamp(a, 0, last);
#define PAIR(x, y) convert_float2(vload2((y) * (in.z / 2) + (x), chroma))
    float2 v = mix(mix(PAIR(a.x, a.y), PAIR(b.x, a.y), t.x), mix(PAIR(a.x, b.y), PAIR(b.x, b.y), t.x), t.y);
#undef PAIR
    vstore2(convert_ushort2_sat_rte(v), p.y * (out.x / 2) + p.x, tint);
}

#define TONES 256  // steps of the tone curve

/** brightness and colour differences (0 to 65472) -> the same after the tone curve, which each colour passes */
inline float3 toned(float y, float2 tint, global const float* curve) {
    float2 c = (tint - 32768) * clamp((y - 512) / 2560, 0.0f, 1.0f);  // what is almost black has no colour
    float3 rgb = (float3)(y + 1.402f * c.y, y - 0.344136f * c.x - 0.714136f * c.y, y + 1.772f * c.x);
    float3 before = clamp(rgb, 0.0f, 65472.0f), at = clamp(rgb * (TONES / 65472.0f), 0.0f, TONES - 0.001f);
    int3 i = convert_int3(at);
    at -= convert_float3(i);
    rgb = (float3)(mix(curve[i.x], curve[i.x + 1], at.x), mix(curve[i.y], curve[i.y + 1], at.y),
                   mix(curve[i.z], curve[i.z + 1], at.z));
    // The curve moves the middle one of the three colours too far from the lowest: red becomes orange. Mostly it
    // keeps its place between the other two instead.
    float least = min(min(before.x, before.y), before.z), most = max(max(before.x, before.y), before.z);
    float bottom = min(min(rgb.x, rgb.y), rgb.z), top = max(max(rgb.x, rgb.y), rgb.z);
    rgb = mix(rgb, bottom + (before - least) * ((top - bottom) / fmax(most - least, 1.0f)), 0.6f);
    // strong colours become brighter, and paler the brighter they are
    float high = max(max(rgb.x, rgb.y), rgb.z), low = min(min(rgb.x, rgb.y), rgb.z);
    float strong = clamp(((high - low) / fmax(high, 0.004f) - 0.3f) * 2.5f, 0.0f, 1.0f);
    rgb += (high - rgb) * (0.15f * strong * high);
    rgb = min(rgb * (1 + 0.2f * strong * (1 - high)), 1.0f) * 65472;
    float l = dot(rgb, (float3)(0.299f, 0.587f, 0.114f));
    return (float3)(l, (rgb.z - l) / 1.772f + 32768, (rgb.x - l) / 1.402f + 32768);
}

/** the brightness in blocks: what is around a place */
kernel void around(global const ushort* wide, global ushort* coarse, int4 out) {
    int2 p = (int2)(get_global_id(0), get_global_id(1)), size = out.xy / COARSE;
    uint sum = 0;
    for (int y = 0; y < COARSE; y++) {
        for (int x = 0; x < COARSE; x++) {
            sum += wide[(p.y * COARSE + y) * out.x + p.x * COARSE + x];
        }
    }
    coarse[p.y * size.x + p.x] = sum / (COARSE * COARSE);
}

/** the coarse picture at a place of the fine one, smoothly (a quadratic spline) */
inline float smooth_at(global const ushort* coarse, int2 p, int4 out) {
    int2 size = out.xy / COARSE;
    float2 at = (convert_float2(p) + 0.5f) / COARSE - 0.5f;
    int2 i = convert_int2(floor(at + 0.5f));
    float2 t = at - convert_float2(i);
    float2 a = 0.5f * (0.5f - t) * (0.5f - t), b = 0.75f - t * t, c = 0.5f * (0.5f + t) * (0.5f + t);
    float v = 0;
    for (int j = -1; j <= 1; j++) {
        int row = clamp(i.y + j, 0, size.y - 1) * size.x;
        float3 line = (float3)(coarse[row + clamp(i.x - 1, 0, size.x - 1)], coarse[row + clamp(i.x, 0, size.x - 1)],
                               coarse[row + clamp(i.x + 1, 0, size.x - 1)]);
        v += (j < 0 ? a.y : j > 0 ? c.y : b.y) * dot(line, (float3)(a.x, b.x, c.x));
    }
    return v;
}

/**
 * `detail`: how much stronger the finest differences become, and the ones to the surroundings.
 * `apart`: so many pixels of the output make one of the input, where a photo is enlarged. The finest differences
 * are that far apart then: closer ones are only what the enlarging put between them.
 */
kernel void finish_luma(global const ushort* wide, global const ushort* coarse, global const ushort* tint,
                        global const float* curve, global uchar* luma, int4 out, float2 detail, int apart) {
    int2 p = (int2)(get_global_id(0), get_global_id(1));
    float c = wide[p.y * out.x + p.x], sum = 0, squares = 0;
    // the difference to the neighbourhood, with the weights 1 4 6 4 1
    const float w[5] = {1, 4, 6, 4, 1};
    float low = 65535, high = 0;
    for (int j = -2; j <= 2; j++) {
        int y = clamp(p.y + j * apart, 0, out.y - 1) * out.x;
        for (int i = -2; i <= 2; i++) {
            float v = wide[y + clamp(p.x + i * apart, 0, out.x - 1)];
            sum += w[i + 2] * w[j + 2] * (v - c);
            squares += w[i + 2] * w[j + 2] * (v - c) * (v - c);
            if (abs(i) < 2 && abs(j) < 2) {
                low = fmin(low, v);
                high = fmax(high, v);
            }
        }
    }
    // noise goes where nothing else is, and edges stay (a guided filter)
    float mean = sum / 256, spread = fmax(squares / 256 - mean * mean, 0.0f);
    float keep = spread / (spread + EVEN * EVEN * 4096);
    float d = -mean * keep, noise = NOISE * 64;
    c += mean * (1 - keep);
    d *= d * d / (d * d + noise * noise);
    // No bright and dark lines along edges. Enlarging makes some already, so there is less room then.
    float room = (apart > 1 ? 0.02f : 0.05f) * (high - low);
    float wider = c - smooth_at(coarse, p, out);
    c = clamp(c + detail.x * d, low - room, high + room);
    // strong edges stay as they are: no glow around them. Up to 5 of 255 levels at the hardest ones.
    wider *= wider * wider / (wider * wider + noise * noise) * exp(-fabs(wider) / 3000);
    c = clamp(c + detail.y * wider, 0.0f, 65472.0f);
    float2 colour = convert_float2(vload2((p.y / 2) * (out.x / 2) + p.x / 2, tint));
    luma[p.y * out.z + p.x] = eight_bits(toned(c, colour, curve).x, p);
}

/** the colour of a place without noise: the mean of its neighbourhood, as far as that is even (a guided filter) */
inline float2 even_colour(global const ushort* tint, int2 p, int4 out) {
    int2 size = out.xy / 2;
    float2 c = convert_float2(vload2(p.y * size.x + p.x, tint)), sum = 0, squares = 0;
    const float w[3] = {1, 2, 1};
    for (int j = -1; j <= 1; j++) {
        int row = clamp(p.y + j, 0, size.y - 1) * size.x;
        for (int i = -1; i <= 1; i++) {
            float2 v = convert_float2(vload2(row + clamp(p.x + i, 0, size.x - 1), tint)) - c;
            sum += w[i + 1] * w[j + 1] * v;
            squares += w[i + 1] * w[j + 1] * v * v;
        }
    }
    float2 mean = sum / 16, spread = fmax(squares / 16 - mean * mean, 0.0f);
    return c + mean * (1 - spread / (spread + EVEN_COLOUR * EVEN_COLOUR * 4096));
}

kernel void finish_chroma(global const ushort* wide, global const ushort* tint, global const float* curve,
                          global uchar* result, int4 out) {
    int2 p = (int2)(get_global_id(0), get_global_id(1));
    global const ushort* a = wide + 2 * p.y * out.x + 2 * p.x;
    float y = 0.25f * ((float)a[0] + a[1] + a[out.x] + a[out.x + 1]);
    float2 v = toned(y, even_colour(tint, p, out), curve).yz;
    v = out.w ? v.yx : v;
    int at = p.y * out.z + 2 * p.x;
    result[at] = convert_uchar_sat_rte(v.x / 256);
    result[at + 1] = convert_uchar_sat_rte(v.y / 256);
}

// ---- the small picture from a raw frame

inline float raw_value(global const uchar* raw, int x, int y, int stride, int bits) {
    global const uchar* row = raw + y * (size_t)stride;
    if (bits == 10) {  // four pixels in five bytes
        global const uchar* p = row + (x >> 2) * 5;
        return (float)((p[x & 3] << 2) | (p[4] >> ((x & 3) << 1) & 3));
    }
    return (float)((global const ushort*)row)[x];
}

/** the lens's gains for red, green, green and blue at a place from 0 to 1 */
inline float4 shading_at(global const float* map, float2 place) {
    float2 f = clamp(place, 0.0f, 1.0f) * (float2)(16, 12);
    int2 i = min(convert_int2(f), (int2)(15, 11));
    f -= convert_float2(i);
    int at = i.y * 17 + i.x;
    return mix(mix(vload4(at, map), vload4(at + 1, map), f.x), mix(vload4(at + 17, map), vload4(at + 18, map), f.x), f.y);
}

inline float tone(global const float* curve, int points, float v) {
    float at = clamp(v, 0.0f, 1.0f) * (points - 1);
    int i = min((int)at, points - 2);
    return mix(curve[2 * i + 1], curve[2 * i + 3], at - i);
}

/** four pixels of brightness and their colour. The sensor's pattern begins with red. */
kernel void quick(global const uchar* raw, global const float* map, global const float* curve, global ushort* luma,
                  global ushort* chroma, int4 in, int4 part, int4 out, float4 black, float4 gains, float4 red,
                  float4 green, float4 blue, float white, int points, int shaded) {
    int2 p = (int2)(get_global_id(0), get_global_id(1));
    float2 scale = convert_float2(part.zw) / convert_float2(out.xy), colours = 0;
    for (int k = 0; k < 4; k++) {
        int2 q = 2 * p + (int2)(k & 1, k >> 1);
        // all blocks of 2x2 pixels that this one covers
        int2 a = (part.xy + convert_int2(convert_float2(q) * scale)) / 2;
        int2 b = max(a + 1, (part.xy + convert_int2(convert_float2(q + 1) * scale)) / 2);
        float4 sum = 0;
        for (int y = a.y; y < b.y; y++) {
            for (int x = a.x; x < b.x; x++) {
                sum += (float4)(raw_value(raw, 2 * x, 2 * y, in.z, in.w), raw_value(raw, 2 * x + 1, 2 * y, in.z, in.w),
                                raw_value(raw, 2 * x, 2 * y + 1, in.z, in.w), raw_value(raw, 2 * x + 1, 2 * y + 1, in.z, in.w));
            }
        }
        float4 v = (sum / ((b.x - a.x) * (b.y - a.y)) - black) / (white - black) * gains;
        if (shaded) {
            v *= shading_at(map, convert_float2(a + b) / convert_float2(in.xy));
        }
        float4 rgb = clamp((float4)(v.x, 0.5f * (v.y + v.z), v.w, 0), 0.0f, 1.0f);
        float r = tone(curve, points, dot(red, rgb)), g = tone(curve, points, dot(green, rgb)), l = tone(curve, points, dot(blue, rgb));
        float y = 0.299f * r + 0.587f * g + 0.114f * l;
        luma[q.y * out.z + q.x] = convert_ushort_sat(y * 1023) << 6;
        colours += 0.25f * (float2)((l - y) / 1.772f, (r - y) / 1.402f);
    }
    ushort2 c = convert_ushort2_sat(colours * 1023 + 512) << (ushort2)(6);
    vstore2(out.w ? c.yx : c, p.y * (out.z / 2) + p.x, chroma);
}

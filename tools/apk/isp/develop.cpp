#include "develop.h"

#include <algorithm>
#include <android/log.h>
#include <array>
#include <chrono>
#include <cmath>
#include <mutex>
#include <optional>
#include <span>
#include <vector>

#include "gpu.h"
#include "image.h"
#include "values.h"

#define LOG(...) __android_log_print(ANDROID_LOG_INFO, "OplusCamPort", __VA_ARGS__)

namespace isp {
namespace {
using namespace aidl::vendor::qti::hardware::camera::offlinecamera;

constexpr int VALUES_STREAM = 100;  // a buffer with a frame's values instead of a picture
constexpr int BLOB = 0x21, RAW16 = 0x20, RAW10 = 0x25, P010 = 0x36, YUV_420_888 = 0x23;

// develop.cl, as text
asm(".pushsection .rodata\nisp_kernels: .incbin \"develop.cl\"\nisp_kernels_end: .byte 0\n.popsection");
extern "C" const char isp_kernels[], isp_kernels_end[];

using Float4 = std::array<float, 4>;
using Int4 = std::array<int32_t, 4>;

std::optional<Image> picture(const std::vector<Stream>& streams, const StreamBuffer& b) {
    auto s = std::find_if(streams.begin(), streams.end(), [&](const Stream& s) { return s.id == b.streamId; });
    return s == streams.end() ? std::nullopt : std::optional<Image>(std::in_place, b.buffer, s->width, s->height, s->format);
}

/** left, top, width and height of the part of the input that fills the output */
Int4 crop(const Values& values, const Image& in) {
    auto region = values.get<int32_t>(SCALER_CROP_REGION);
    const Int4 whole = {0, 0, in.width, in.height};
    if (region.size() != 4 || region[0] < 0 || region[1] < 0 || region[2] <= 0 || region[3] <= 0 ||
        region[0] + region[2] > in.width || region[1] + region[3] > in.height) {
        return whole;
    }
    return {region[0], region[1], region[2], region[3]};
}

// The tone step. OnePlus's camera brings the average light of a photo to a fixed value and then applies a
// fixed curve. Both were measured: photos of the same scenes, taken with both cameras.
using Curve = std::array<float, 257>;
constexpr float TARGET = 0.082f;        // average light, 1 is white
constexpr float LONG_TARGET = 0.070f;   // of a photo from long exposed frames
constexpr int64_t LONG = 60'000'000;    // ns
constexpr float STRONGEST = 3.0f;       // brightening
constexpr float WEAKEST = 0.6f;         // in dim light. In bright light the driver's exposure stays.
constexpr float DIM = 800, BRIGHT = 100;  // sensitivities
/** level -> level of the finished picture */
constexpr float CURVE[][2] = {{0, 0},      {8, 11},     {16, 21},    {24, 30},    {34, 42.5f}, {46, 61},
                              {58, 82.5f}, {72, 104.5f}, {88, 126},  {104, 149},  {122, 168},  {142, 183},
                              {165, 197},  {190, 210},  {215, 224},  {238, 240},  {255, 255}};

/** the same for the main lens, whose photos have brighter middle tones */
constexpr float MAIN_CURVE[][2] = {{0, 0}, {8, 11.5f}, {16, 22}, {24, 31}, {34, 43.5f}, {46, 61},
                                   {58, 85}, {72, 112.5f}, {88, 137.5f}, {104, 162}, {122, 176.5f},
                                   {142, 187.5f}, {165, 200.5f}, {190, 213.5f}, {215, 227}, {238, 242}, {255, 255}};

/**
 * What differs between the lenses. Measured like the tones, and each value was tried on scenes that it was not
 * taken from. For the ultrawide and the tele there were too few scenes to say more than that these values fit.
 */
struct Look {
    std::span<const float[2]> curve;
    float reach;                  // a photo that needs brightening gets this power of it: dark scenes stay darker
    std::array<float, 2> detail;  // how much stronger the finest differences become, and those to the surroundings
    float enlarged;               // the first of these for a photo that is enlarged
};
constexpr Look MAIN = {MAIN_CURVE, 0.75f, {1.2f, 0.7f}, 0.6f};
constexpr Look FRONT = {CURVE, 1, {1, 0}, 1};
constexpr Look OTHER = {CURVE, 1, {0.6f, 0}, 0.6f};

const Look& look(const Values& values) {
    const auto lens = values.get<float>(LENS_FOCAL_LENGTH);  // mm: 2.3 ultrawide, 3.2 front, 5.6 main, 12.2 tele
    const float mm = lens.empty() ? 0 : lens[0];
    return mm > 4 && mm < 9 ? MAIN : mm > 2.8f && mm <= 4 ? FRONT : OTHER;
}

float light(float level) { return level <= 0.04045f ? level / 12.92f : std::pow((level + 0.055f) / 1.055f, 2.4f); }
float level(float light) { return light <= 0.0031308f ? light * 12.92f : 1.055f * std::pow(light, 1 / 2.4f) - 0.055f; }

/** brighter by `gain`, white stays white */
float lifted(float light, float gain) { return gain * light / (1 + (gain - 1) * light); }

/** the share of each level, of 256, from every 8th pixel and line. What was tapped counts for more. */
std::array<float, 256> levels(const Image& in, const Int4& part, std::span<const int32_t> tapped) {
    std::array<float, 256> share{};
    auto add = [&](const Int4& area, float weight) {
        std::array<uint32_t, 256> count{};
        uint32_t all = 0;
        for (int y = area[1]; y < area[1] + area[3]; y += 8) {
            auto line = reinterpret_cast<const uint16_t*>(in.data + static_cast<size_t>(y) * in.stride);
            for (int x = area[0]; x < area[0] + area[2]; x += 8, all++) {
                count[line[x] >> 8]++;
            }
        }
        for (size_t i = 0; i < count.size() && all > 0; i++) {
            share[i] += weight * static_cast<float>(count[i]) / static_cast<float>(all);
        }
    };
    add(part, 1);
    if (tapped.size() == 5 && tapped[4] > 0) {  // left, top, right, bottom, weight
        const int x = std::clamp(tapped[0], 0, in.width), y = std::clamp(tapped[1], 0, in.height);
        const int right = std::clamp(tapped[2], x, in.width), bottom = std::clamp(tapped[3], y, in.height);
        if ((right - x) * (bottom - y) < in.width * in.height / 4) {
            add({x, y, right - x, bottom - y}, 0.6f);
        }
    }
    return share;
}

/** the gain that brings the average light to the target */
float gain(const std::array<float, 256>& levels, float target, float sensitivity) {
    auto average = [&](float gain) {
        double sum = 0, pixels = 0;
        for (size_t i = 0; i < levels.size(); i++) {
            sum += levels[i] * lifted(light(static_cast<float>(i) / 255), gain);
            pixels += levels[i];
        }
        return pixels > 0 ? sum / pixels : target;
    };
    const float dim = std::clamp(std::log(sensitivity / BRIGHT) / std::log(DIM / BRIGHT), 0.0f, 1.0f);
    float low = std::pow(WEAKEST, dim), high = STRONGEST;
    for (int i = 0; i < 16; i++) {
        const float middle = std::sqrt(low * high);
        (average(middle) < target ? low : high) = middle;
    }
    return low;
}

Curve tones(float gain, const Look& look) {
    Curve curve{};
    if (gain > 1) {
        gain = std::pow(gain, look.reach);
    }
    size_t k = 0;
    for (size_t i = 0; i < curve.size(); i++) {
        const float at = 255 * level(lifted(light(static_cast<float>(i) / 256), gain));
        while (k + 2 < look.curve.size() && at > look.curve[k + 1][0]) {
            k++;
        }
        const auto [x0, y0] = look.curve[k];
        const auto [x1, y1] = look.curve[k + 1];
        curve[i] = std::clamp((y0 + (y1 - y0) * (at - x0) / (x1 - x0)) / 255, 0.0f, 1.0f);
    }
    return curve;
}

constexpr int COARSE = 8;  // as in develop.cl

size_t chroma_size(const Image& i) { return static_cast<size_t>(i.stride) * i.height / 2; }

/** finish() without the GPU: the nearest pixels, and the tone curve for the brightness only */
void finish_plainly(const Values& values, const Image& in, const Image& out) {
    const Int4 part = crop(values, in);
    const Curve curve = tones(gain(levels(in, part, {}), TARGET, DIM), look(values));
    for (int y = 0; y < out.height; y++) {
        const int row = part[1] + static_cast<int>(static_cast<int64_t>(y) * part[3] / out.height);
        auto from = reinterpret_cast<const uint16_t*>(in.data + static_cast<size_t>(row) * in.stride);
        auto colours = reinterpret_cast<const uint16_t*>(in.chroma + static_cast<size_t>(row / 2) * in.stride);
        for (int x = 0; x < out.width; x++) {
            const int column = part[0] + static_cast<int>(static_cast<int64_t>(x) * part[2] / out.width);
            out.data[static_cast<size_t>(y) * out.stride + x] = static_cast<uint8_t>(255 * curve[from[column] >> 8]);
            if ((y & 1) == 0) {
                out.chroma[static_cast<size_t>(y / 2) * out.stride + x] =
                        static_cast<uint8_t>(colours[(column & ~1) + (out.cr_first ? 1 - (x & 1) : x & 1)] >> 8);
            }
        }
    }
}

/** a finished 10-bit picture -> the 8-bit one for the file */
bool finish(Gpu& gpu, const Values& values, const Image& in, const Image& out) {
    if (out.width < COARSE || out.height < COARSE) {
        return false;
    }
    const size_t luma = static_cast<size_t>(in.stride) * in.height, result = static_cast<size_t>(out.stride) * out.height;
    const size_t pixels = static_cast<size_t>(out.width) * out.height;
    const Int4 part = crop(values, in), size = {in.width, in.height, in.stride / 2, 0};
    const auto sensitivity = values.get<int32_t>(SENSOR_SENSITIVITY);
    const auto time = values.get<int64_t>(SENSOR_EXPOSURE_TIME);
    const float brighter = gain(levels(in, part, values.get<int32_t>(CONTROL_AE_REGIONS)),
                                !time.empty() && time[0] > LONG ? LONG_TARGET : TARGET,
                                sensitivity.empty() ? DIM : static_cast<float>(sensitivity[0]));
    const Look& lens = look(values);
    const Curve curve = tones(brighter, lens);
    LOG("brightened by %.2f, sensitivity %d", brighter, sensitivity.empty() ? 0 : sensitivity[0]);
    Gpu::Buffer y(gpu, luma), c(gpu, chroma_size(in)), wide(gpu, sizeof(uint16_t) * pixels);
    Gpu::Buffer tint(gpu, sizeof(uint16_t) * pixels / 2), tone(gpu, sizeof(curve));
    Gpu::Buffer out_y(gpu, result), out_c(gpu, chroma_size(out)), coarse(gpu, sizeof(uint16_t) * pixels / (COARSE * COARSE));
    const Int4 target = {out.width, out.height, out.stride, out.cr_first ? 1 : 0};
    // at zoom, and with the front camera, whose photos are enlarged as well. More than 2 is no better.
    const int apart = std::clamp(static_cast<int>(std::lround(static_cast<float>(out.width) / static_cast<float>(part[2]))), 1, 2);
    const std::array<float, 2> detail = {apart > 1 ? lens.enlarged : lens.detail[0], lens.detail[1]};
    gpu.write(y, in.data, luma);
    gpu.write(c, in.chroma, chroma_size(in));
    gpu.write(tone, curve.data(), sizeof(curve));
    gpu.run("resize", out.width, out.height, {y, wide, size, part, target});
    gpu.run("resize_chroma", out.width / 2, out.height / 2, {c, tint, size, part, target});
    gpu.run("around", out.width / COARSE, out.height / COARSE, {wide, coarse, target});
    gpu.run("finish_luma", out.width, out.height, {wide, coarse, tint, tone, out_y, target, detail, apart});
    gpu.run("finish_chroma", out.width / 2, out.height / 2, {wide, tint, tone, out_c, target});
    gpu.read(out_y, out.data, result);
    gpu.read(out_c, out.chroma, chroma_size(out));
    return !gpu.failed();
}

/** a raw frame -> a small picture, for the thumbnail that is there at once */
bool preview(Gpu& gpu, const Values& values, const Image& in, const Image& out) {
    // the GPU always writes 16 bits
    const bool eight = out.format == YUV_420_888;
    const int row = eight ? 2 * out.stride : out.stride;
    const size_t raw = static_cast<size_t>(in.stride) * in.height, result = static_cast<size_t>(row) * out.height;
    auto gains = values.get<float>(COLOR_CORRECTION_GAINS);
    auto matrix = values.get<Fraction>(COLOR_CORRECTION_TRANSFORM);
    auto curve = values.get<float>(TONEMAP_CURVE_GREEN);            // pairs
    auto shading = values.get<float>(STATISTICS_LENS_SHADING_MAP);
    auto black = values.get<float>(SENSOR_DYNAMIC_BLACK_LEVEL);
    if (gains.size() != 4 || matrix.size() != 9) {
        return false;
    }
    std::array<float, 2 * 65> usual;  // some modes don't tell the curve
    if (curve.size() < 4) {
        for (size_t i = 0; i < usual.size() / 2; i++) {
            usual[2 * i] = static_cast<float>(i) / 64;
            usual[2 * i + 1] = level(usual[2 * i]);
        }
        curve = usual;
    }
    Gpu::Buffer mosaic(gpu, raw), map(gpu, sizeof(float) * 4 * 17 * 13), tones(gpu, curve.size_bytes());
    Gpu::Buffer out_y(gpu, result), out_c(gpu, result / 2);
    const bool shaded = shading.size() == 4 * 17 * 13;
    gpu.write(mosaic, in.data, raw);
    gpu.write(tones, curve.data(), curve.size_bytes());
    if (shaded) {
        gpu.write(map, shading.data(), shading.size_bytes());
    }
    std::array<Float4, 3> rows{};
    for (int i = 0; i < 9; i++) {
        rows[i / 3][i % 3] = static_cast<float>(matrix[i].number) / static_cast<float>(std::max(1, matrix[i].of));
    }
    const Float4 zero = black.size() == 4 ? Float4{black[0], black[1], black[2], black[3]} : Float4{64, 64, 64, 64};
    const Float4 balance = {gains[0], gains[1], gains[2], gains[3]};
    const Int4 part = crop(values, in), size = {in.width, in.height, in.stride, in.format == RAW10 ? 10 : 16};
    const Int4 target = {out.width, out.height, row / 2, out.cr_first ? 1 : 0};
    const auto limit = values.get<int32_t>(SENSOR_DYNAMIC_WHITE_LEVEL);
    const float white = in.format == RAW10 || limit.empty() ? 1023 : static_cast<float>(limit[0]);
    const int points = static_cast<int>(curve.size() / 2), corrected = shaded ? 1 : 0;
    gpu.run("quick", out.width / 2, out.height / 2,
            {mosaic, map, tones, out_y, out_c, size, part, target, zero, balance, rows[0], rows[1], rows[2], white, points, corrected});
    if (!eight) {
        gpu.read(out_y, out.data, result);
        gpu.read(out_c, out.chroma, result / 2);
        return !gpu.failed();
    }
    std::vector<uint16_t> wide(result / 2);
    auto copy = [&](const Gpu::Buffer& from, uint8_t* to, size_t count) {
        gpu.read(from, wide.data(), 2 * count);
        std::transform(wide.begin(), wide.begin() + static_cast<ptrdiff_t>(count), to,
                       [](uint16_t v) { return static_cast<uint8_t>(v >> 8); });
    };
    copy(out_y, out.data, result / 2);
    copy(out_c, out.chroma, result / 4);
    return !gpu.failed();
}
}  // namespace

bool develop(const std::string& client, const OfflineSessionConfigureInfo& config, const OfflineRequestInfo& request,
             const std::string& folder, CameraMetadata& result) {
    static std::mutex one;  // the engine works on several photos at a time
    std::lock_guard l(one);
    static Gpu gpu(isp_kernels, isp_kernels_end - isp_kernels, folder + "/isp.cache");
    const auto start = std::chrono::steady_clock::now();

    std::vector<uint8_t>& values = result.metadata;
    const StreamBuffer* source = nullptr;
    for (const auto& frame : request.inputs) {
        if (values.empty()) {
            values = frame.metadata.metadata;
        }
        for (const auto& b : frame.buffers) {
            if (b.streamId != VALUES_STREAM) {
                source = source == nullptr ? &b : source;
            } else if (values.empty()) {
                Image block(b.buffer, 1, 1, BLOB);
                uint32_t size = 0;  // the block begins with it
                if (block) {
                    memcpy(&size, block.data, sizeof(size));
                    values.assign(block.data, block.data + std::min<size_t>(size, block.size));
                }
            }
        }
    }
    if (source == nullptr || request.output.buffers.empty()) {
        return false;
    }
    auto in = picture(config.streams, *source), out = picture(config.streams, request.output.buffers[0]);
    bool done = false;
    if (in && out && *in && *out) {
        if (in->format == P010 && out->format == YUV_420_888) {
            if (!gpu.ready() || !finish(gpu, Values(values), *in, *out)) {
                LOG("no GPU for this photo");
                finish_plainly(Values(values), *in, *out);
            }
            done = true;
        } else if (gpu.ready() && (in->format == RAW10 || in->format == RAW16) &&
                   (out->format == P010 || out->format == YUV_420_888)) {
            done = preview(gpu, Values(values), *in, *out);
        }
        LOG("%s: %dx%d of format %x -> %dx%d of format %x, %s first, %s, %lld ms", client.c_str(), in->width, in->height, in->format,
            out->width, out->height, out->format, out->cr_first ? "red" : "blue", done ? "done" : "FAILED",
            static_cast<long long>((std::chrono::steady_clock::now() - start) / std::chrono::milliseconds(1)));
    }
    return done;
}
}  // namespace isp

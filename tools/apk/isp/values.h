// Reads a frame's values from the memory layout of Android's camera_metadata.
#pragma once
#include <cstdint>
#include <cstring>
#include <span>

namespace isp {
enum Tag : uint32_t {  // android.*
    COLOR_CORRECTION_TRANSFORM = 0x00001,
    COLOR_CORRECTION_GAINS = 0x00002,
    CONTROL_AE_REGIONS = 0x10004,
    LENS_FOCAL_LENGTH = 0x80002,
    SCALER_CROP_REGION = 0xd0000,
    SENSOR_EXPOSURE_TIME = 0xe0000,
    SENSOR_SENSITIVITY = 0xe0002,
    SENSOR_DYNAMIC_BLACK_LEVEL = 0xe001c,
    SENSOR_DYNAMIC_WHITE_LEVEL = 0xe001d,
    STATISTICS_LENS_SHADING_CORRECTION_MAP = 0x11000a,
    STATISTICS_LENS_SHADING_MAP = 0x11000b,
    TONEMAP_CURVE_GREEN = 0x130001,
};

struct Fraction {
    int32_t number, of;
};

class Values {
  public:
    explicit Values(std::span<const uint8_t> data) : data(data) {}

    template <class T>
    std::span<const T> get(uint32_t tag) const {
        struct Header {
            uint32_t size, version, flags, entries, entry_capacity, entries_start, data, data_capacity, data_start;
        } h;
        struct Entry {
            uint32_t tag, count, offset;
            uint8_t type, reserved[3];
        } e;
        if (data.size() < sizeof(h)) {
            return {};
        }
        memcpy(&h, data.data(), sizeof(h));
        for (size_t i = 0, at = h.entries_start; i < h.entries && at + sizeof(e) <= data.size(); i++, at += sizeof(e)) {
            memcpy(&e, data.data() + at, sizeof(e));
            if (e.tag == tag) {
                const size_t size = e.count * sizeof(T);
                const size_t from = size <= 4 ? at + offsetof(Entry, offset) : h.data_start + e.offset;
                if (from + size > data.size() || from % alignof(T) != 0) {
                    return {};
                }
                return {reinterpret_cast<const T*>(data.data() + from), e.count};
            }
        }
        return {};
    }

  private:
    std::span<const uint8_t> data;
};
}  // namespace isp

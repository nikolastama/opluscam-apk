// The engine's buffers, as memory.
#pragma once
#include <android/hardware_buffer.h>
#include <cstdint>
#include <span>

#include "offline.h"

namespace isp {
/** the public object for a native_handle_t, or nullptr; `handle` stays the caller's */
AHardwareBuffer* open(const void* handle, int width, int height, int format);
const void* native(const AHardwareBuffer* buffer);

/** a buffer that the CPU reads or writes until the object goes */
class Image {
  public:
    Image(const aidl::android::hardware::camera::device::NativeHandle& handle, int width, int height, int format);
    ~Image();
    Image(const Image&) = delete;
    Image& operator=(const Image&) = delete;
    explicit operator bool() const { return data != nullptr; }

    int width;
    int height;
    int format;
    uint8_t* data = nullptr;    // the first plane
    uint8_t* chroma = nullptr;  // the second one, Cb and Cr (or Cr and Cb) next to each other
    int stride = 0;             // bytes from row to row, in both planes
    size_t size = 0;            // of raw frames and other plain memory
    bool cr_first = false;

  private:
    void planes(const aidl::android::hardware::camera::device::NativeHandle& handle);
    void plain(int fd);
    void sync(uint64_t when) const;
    int file = -1;
    AHardwareBuffer* buffer = nullptr;
};
}  // namespace isp

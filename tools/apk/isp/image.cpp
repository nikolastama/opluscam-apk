#include "image.h"

#include <android/log.h>
#include <cstring>
#include <dlfcn.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>
#include <vector>

namespace isp {
namespace {
constexpr int YUV_420_888 = 0x23, P010 = 0x36;
/** the names that Qualcomm's allocator can have for the same layout */
constexpr int P010_VENUS = 0x7fa30c0a, NV12 = 0x7fa30c04, NV21 = 0x11, NV21_ZSL = 0x113;
constexpr uint64_t CPU = AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN | AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN;
constexpr int32_t CLONE = 3;  // AHARDWAREBUFFER_CREATE_FROM_HANDLE_METHOD_CLONE

struct Handle {  // native_handle_t, followed by the file descriptors and the numbers
    int version = 3 * sizeof(int);
    int fds;
    int ints;
};
}  // namespace

// these functions are in every Android's libnativewindow.so, but not in the NDK's
const void* native(const AHardwareBuffer* buffer) {
    static const auto get = reinterpret_cast<const void* (*)(const AHardwareBuffer*)>(dlsym(RTLD_DEFAULT, "AHardwareBuffer_getNativeHandle"));
    return get == nullptr ? nullptr : get(buffer);
}

AHardwareBuffer* open(const void* handle, int width, int height, int format) {
    using Create = int (*)(const AHardwareBuffer_Desc*, const void*, int32_t, AHardwareBuffer**);
    static const auto create = reinterpret_cast<Create>(dlsym(RTLD_DEFAULT, "AHardwareBuffer_createFromHandle"));
    // the allocator checks the format, and may know it by another name
    const int yuv[] = {format, NV21, NV21_ZSL, NV12, YUV_420_888}, ten[] = {format, P010, P010_VENUS};
    const bool wide = format == P010 || format == P010_VENUS;
    // it checks the row length as well, which is a multiple of one of these
    for (int multiple : {1, 64, 128, 256, 512}) {
        for (int name : wide ? std::span<const int>(ten) : std::span<const int>(yuv)) {
            AHardwareBuffer_Desc desc{};
            desc.width = width;
            desc.height = height;
            desc.layers = 1;
            desc.format = name;
            desc.usage = CPU;
            desc.stride = (width + multiple - 1) / multiple * multiple;
            AHardwareBuffer* buffer = nullptr;
            if (create != nullptr && create(&desc, handle, CLONE, &buffer) == 0) {
                return buffer;
            }
        }
    }
    return nullptr;
}

Image::Image(const aidl::android::hardware::camera::device::NativeHandle& handle, int width, int height, int format)
    : width(width), height(height), format(format) {
    if (handle.fds.empty()) {
        return;
    }
    if (format == YUV_420_888 || format == P010) {
        planes(handle);
    } else {
        plain(handle.fds[0]);
    }
    if (data == nullptr) {
        __android_log_print(ANDROID_LOG_WARN, "OplusCamPort", "can't open a buffer of %dx%d, format %x", width, height, format);
    }
}

/** pictures: Android's allocator knows where the planes are */
void Image::planes(const aidl::android::hardware::camera::device::NativeHandle& handle) {
    std::vector<int> native(3);
    const Handle head{.fds = static_cast<int>(handle.fds.size()), .ints = static_cast<int>(handle.ints.size())};
    memcpy(native.data(), &head, sizeof(head));
    native.insert(native.end(), handle.fds.begin(), handle.fds.end());
    native.insert(native.end(), handle.ints.begin(), handle.ints.end());
    buffer = open(native.data(), width, height, format);
    AHardwareBuffer_Planes p{};
    if (buffer == nullptr || AHardwareBuffer_lockPlanes(buffer, CPU, -1, nullptr, &p) != 0) {
        return;
    }
    stride = static_cast<int>(p.planes[0].rowStride);
    data = static_cast<uint8_t*>(p.planes[0].data);
    auto cb = static_cast<uint8_t*>(p.planes[1].data), cr = static_cast<uint8_t*>(p.planes[2].data);
    // some allocators know only the first plane of Qualcomm's 10-bit format, which has rows in 32s
    chroma = p.planeCount < 3 ? data + static_cast<ptrdiff_t>(stride) * ((height + 31) & ~31) : cb < cr ? cb : cr;
    cr_first = p.planeCount == 3 && cr < cb;
}

/** raw frames and blocks of values: memory from the first byte on */
void Image::plain(int fd) {
    const off_t bytes = lseek(fd, 0, SEEK_END);
    void* memory = bytes <= 0 ? MAP_FAILED : mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (memory != MAP_FAILED) {
        data = static_cast<uint8_t*>(memory);
        size = bytes;
        stride = static_cast<int>(bytes / height);
        file = fd;
        sync(DMA_BUF_SYNC_START);
    }
}

void Image::sync(uint64_t when) const {
    dma_buf_sync s{.flags = when | DMA_BUF_SYNC_RW};
    ioctl(file, DMA_BUF_IOCTL_SYNC, &s);
}

Image::~Image() {
    if (size != 0) {
        sync(DMA_BUF_SYNC_END);
        munmap(data, size);
    } else if (data != nullptr) {
        AHardwareBuffer_unlock(buffer, nullptr);
    }
    if (buffer != nullptr) {
        AHardwareBuffer_release(buffer);
    }
}
}  // namespace isp

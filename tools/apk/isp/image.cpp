#include "image.h"

#include <android/log.h>
#include <cstring>
#include <dlfcn.h>
#include <linux/dma-buf.h>
#include <map>
#include <mutex>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>
#include <utility>
#include <vector>

namespace isp {
namespace {
constexpr int YUV_420_888 = 0x23, P010 = 0x36;
/** the names that Qualcomm's allocator can have for the same layout */
constexpr int P010_VENUS = 0x7fa30c0a, NV12 = 0x7fa30c04, NV12_PLAIN = 0x109, NV21 = 0x11, NV21_ZSL = 0x113, YV12 = 0x32315659;
constexpr uint64_t CPU = AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN | AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN;
constexpr int32_t CLONE = 3;  // AHARDWAREBUFFER_CREATE_FROM_HANDLE_METHOD_CLONE

struct Handle {  // native_handle_t, followed by the file descriptors and the numbers
    int version = 3 * sizeof(int);
    int fds;
    int ints;
};

constexpr int rows(int height, int multiple) { return (height + multiple - 1) / multiple * multiple; }
}  // namespace

/** bytes of a pixel in the first plane */
uint32_t bytes(uint32_t format) {
    switch (format) {
        case AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM:
        case AHARDWAREBUFFER_FORMAT_R8G8B8X8_UNORM:
        case AHARDWAREBUFFER_FORMAT_R10G10B10A2_UNORM:
        case 5:  // BGRA
            return 4;
        case AHARDWAREBUFFER_FORMAT_R16G16B16A16_FLOAT:
            return 8;
        case AHARDWAREBUFFER_FORMAT_R8G8B8_UNORM:
            return 3;
        case AHARDWAREBUFFER_FORMAT_R5G6B5_UNORM:
        case AHARDWAREBUFFER_FORMAT_YCbCr_P010:
        case 0x20:  // RAW16
        case P010_VENUS:
            return 2;
        default:
            return 1;
    }
}

int lock(AHardwareBuffer* buffer, uint64_t usage, int fence, const ARect* part, AHardwareBuffer_Planes* p) {
    const int error = AHardwareBuffer_lockPlanes(buffer, usage, fence, part, p);
    if (error != 0 || p->planeCount != 1) {
        return error;
    }
    AHardwareBuffer_Desc desc{};
    AHardwareBuffer_describe(buffer, &desc);
    // Android says -1 if the rows of the planes, which it doesn't tell here, differ in length
    if (static_cast<int32_t>(p->planes[0].rowStride) <= 0) {
        p->planes[0].pixelStride = bytes(desc.format);
        p->planes[0].rowStride = desc.stride * bytes(desc.format);
    }
    // ColorOS tells the planes of Qualcomm's own formats as well, Android itself only the first one
    const int format = static_cast<int>(desc.format), height = static_cast<int>(desc.height);
    const bool ten = format == P010_VENUS;
    if (!ten && format != NV12 && format != NV12_PLAIN && format != NV21_ZSL) {
        return error;
    }
    const uint32_t row = p->planes[0].rowStride, one = ten ? 2 : 1;  // bytes of a value
    auto chroma = static_cast<uint8_t*>(p->planes[0].data) + static_cast<size_t>(row) * rows(height, format == NV21_ZSL ? 64 : 32);
    p->planeCount = 3;
    p->planes[0].pixelStride = one;
    p->planes[1] = {.data = format == NV21_ZSL ? chroma + one : chroma, .pixelStride = 2 * one, .rowStride = row};
    p->planes[2] = {.data = format == NV21_ZSL ? chroma : chroma + one, .pixelStride = 2 * one, .rowStride = row};
    return error;
}

int lock(AHardwareBuffer* buffer, uint64_t usage, int fence, const ARect* part, void** data, int32_t* pixel, int32_t* row) {
    int error = AHardwareBuffer_lockAndGetInfo(buffer, usage, fence, part, data, pixel, row);
    if (error != 0) {
        // Android gives up if the planes have pixels of different sizes, as most pictures have; the lock itself works
        error = AHardwareBuffer_lock(buffer, usage, -1, part, data);
        AHardwareBuffer_Desc desc{};
        AHardwareBuffer_describe(buffer, &desc);
        *pixel = static_cast<int32_t>(bytes(desc.format));
        *row = static_cast<int32_t>(desc.stride * bytes(desc.format));
    }
    return error;
}

/**
 * The format that the allocator chose for a buffer whose own one leaves the layout open, or 0 if it can't be told. It is
 * in the allocator's record of the buffer, which is not the same on every ROM:
 * ColorOS: 2 files, a mark, flags, width, height, the wanted width and height, the format.
 * LineageOS (snapalloc): 2 files, nothing, view, flags, row in bytes, row, height, wanted width and height, format.
 */
int allocated(const void* handle, bool* coloros) {
    constexpr int FILES = 2, MARK = 0x676d736d;  // "gmsm"
    constexpr int COLOROS = 11, SNAPALLOC = 13;  // the place of the format
    auto h = static_cast<const int*>(handle);
    if (h == nullptr || h[1] != FILES) {
        return 0;
    }
    const int size = 3 + h[1] + h[2];
    *coloros = size > COLOROS && h[5] == MARK;
    if (*coloros) {
        return h[COLOROS];
    }
    const int format = size > SNAPALLOC ? h[SNAPALLOC] : 0;
    for (int known : {NV12_PLAIN, NV12, NV21, NV21_ZSL, YV12, P010, P010_VENUS}) {
        if (format == known) {
            return format;
        }
    }
    return 0;
}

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
    if (buffer == nullptr || lock(buffer, CPU, -1, nullptr, &p) != 0) {
        return;
    }
    stride = static_cast<int>(p.planes[0].rowStride);
    data = static_cast<uint8_t*>(p.planes[0].data);
    auto cb = static_cast<uint8_t*>(p.planes[1].data), cr = static_cast<uint8_t*>(p.planes[2].data);
    chroma = p.planeCount < 3 ? data + static_cast<ptrdiff_t>(stride) * rows(height, 32) : cb < cr ? cb : cr;
    cr_first = p.planeCount == 3 ? cr < cb : format == YUV_420_888;  // the engine's own pictures are NV21
}

/** raw frames and blocks of values: memory from the first byte on */
void Image::plain(int fd) {
    const off_t bytes = lseek(fd, 0, SEEK_END);
    void* memory = bytes <= 0 ? MAP_FAILED : mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (memory != MAP_FAILED) {
        data = static_cast<uint8_t*>(memory);
        size = bytes;
        stride = static_cast<int>(bytes / height / 8 * 8);  // the memory may be a little larger than the picture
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

// The engine's libraries call this in place of Android's, see LOCKS in native.py.
extern "C" __attribute__((visibility("default"))) int PHardwareBuffer_lockPlanes(AHardwareBuffer* buffer, uint64_t usage, int32_t fence,
                                                                      const ARect* part, AHardwareBuffer_Planes* planes) {
    return isp::lock(buffer, usage, fence, part, planes);
}
// The engine has its own function for this, which knows ColorOS's allocator only. With LineageOS's it took the width
// of a camera picture for its format, and then red for blue.
extern "C" __attribute__((visibility("default"))) int camApsBufferGetPixelFormat(AHardwareBuffer* buffer, int* result) {
    constexpr int CR_FIRST = 0, CB_FIRST = 1, PLANAR = 2;  // what the engine expects
    if (buffer == nullptr || result == nullptr) {
        return -1;
    }
    bool coloros = false;
    const int format = isp::allocated(isp::native(buffer), &coloros);
    switch (format) {
        case 0:
            break;
        case isp::NV21_ZSL:
            *result = CR_FIRST;
            return 0;
        case isp::NV12_PLAIN:
            *result = CB_FIRST;
            return 0;
        case isp::YV12:
            *result = PLANAR;
            return 0;
        default:  // the engine's own function gives any other format as it is
            *result = coloros ? format : format == isp::NV21 ? CR_FIRST : format == isp::NV12 ? CB_FIRST : format;
            return 0;
    }
    // Another allocator: see where the planes are. It does the same with all buffers of one kind.
    static std::mutex one;
    static std::map<std::pair<uint32_t, uint64_t>, int> seen;
    AHardwareBuffer_Desc desc{};
    AHardwareBuffer_describe(buffer, &desc);
    std::lock_guard l(one);
    auto [kind, first] = seen.try_emplace({desc.format, desc.usage}, CR_FIRST);
    if (first) {
        AHardwareBuffer_Planes p{};
        const int error = isp::lock(buffer, AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN, -1, nullptr, &p);
        if (error == 0) {
            if (p.planeCount == 3) {
                kind->second = p.planes[1].pixelStride == 1 ? PLANAR : p.planes[1].data < p.planes[2].data ? CB_FIRST : CR_FIRST;
            }
            AHardwareBuffer_unlock(buffer, nullptr);
        } else {
            seen.erase(kind);  // the next buffer may tell
            *result = CR_FIRST;
            return 0;
        }
        __android_log_print(ANDROID_LOG_INFO, "OplusCamPort", "unknown allocator: format %x, usage %llx has layout %d",
                            desc.format, static_cast<unsigned long long>(desc.usage), kind->second);
    }
    *result = kind->second;
    return 0;
}

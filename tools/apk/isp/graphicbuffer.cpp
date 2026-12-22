// Android's internal GraphicBuffer, as far as OnePlus's libsharebuffer_impl.so uses it, on top of the public
// AHardwareBuffer. The real one, in libui.so, asks a system service that is closed to ordinary apps, and
// ends the process without it.
#define EGL_EGLEXT_PROTOTYPES
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <cstring>
#include <string>

#include "image.h"

#define EXPORT __attribute__((visibility("default")))

struct native_handle;
struct android_ycbcr {
    void *y, *cb, *cr;
    size_t ystride, cstride, chroma_step;
    uint32_t reserved[8];
};

namespace android {
class RefBase {  // libutils.so
  protected:
    RefBase();
    virtual ~RefBase();
    virtual void onFirstRef();
    virtual void onLastStrongRef(const void* id);
    virtual bool onIncStrongAttempted(uint32_t flags, const void* id);
    virtual void onLastWeakRef(const void* id);

  private:
    void* refs;
};

class GraphicBuffer : public RefBase {
  public:
    EXPORT GraphicBuffer(const native_handle* handle, int method, uint32_t width, uint32_t height, int format,
                         uint32_t layers, uint64_t usage, uint32_t stride);
    EXPORT GraphicBuffer(uint32_t width, uint32_t height, int format, uint32_t usage, std::string name);
    ~GraphicBuffer() override;
    EXPORT int lock(uint32_t usage, void** data, int* pixel, int* row);
    EXPORT int lockAsync(uint32_t usage, void** data, int fence, int* pixel, int* row);
    EXPORT int lockYCbCr(uint32_t usage, android_ycbcr* planes);
    EXPORT int lockAsyncYCbCr(uint32_t usage, android_ycbcr* planes, int fence);
    EXPORT int unlock();
    EXPORT int unlockAsync(int* fence);
    EXPORT void* getNativeBuffer() const;

    // the memory comes from the caller, in the size of the real class
    static void operator delete(void* p) { ::operator delete(p); }

  private:
    void describe();
    // the caller reads these fields: the start of ANativeWindowBuffer
    [[maybe_unused]] uint8_t common[56]{};
    int32_t width = 0, height = 0, stride = 0, format = 0, old_usage = 0;
    [[maybe_unused]] uint64_t layers = 1;
    [[maybe_unused]] void* reserved = nullptr;
    const void* handle = nullptr;
    uint64_t usage = 0;
    AHardwareBuffer* buffer = nullptr;
};

// HandleWrapMethod is an enum inside the class, and the name of the constructor has it
extern "C" EXPORT void port_wrap(void*, const native_handle*, int, uint32_t, uint32_t, int, uint32_t, uint64_t, uint32_t)
        __asm__("_ZN7android13GraphicBufferC1EPK13native_handleNS0_16HandleWrapMethodEjjijmj");
void port_wrap(void* at, const native_handle* handle, int method, uint32_t width, uint32_t height, int format,
               uint32_t layers, uint64_t usage, uint32_t stride) {
    new (at) GraphicBuffer(handle, method, width, height, format, layers, usage, stride);
}

GraphicBuffer::GraphicBuffer(const native_handle* native, int, uint32_t width, uint32_t height, int format, uint32_t,
                             uint64_t, uint32_t)
    : buffer(isp::open(native, static_cast<int>(width), static_cast<int>(height), format)) {
    describe();
}

GraphicBuffer::GraphicBuffer(uint32_t width, uint32_t height, int format, uint32_t usage, std::string) {
    AHardwareBuffer_Desc desc{};
    desc.width = width;
    desc.height = height;
    desc.layers = 1;
    desc.format = format;
    desc.usage = usage;
    AHardwareBuffer_allocate(&desc, &buffer);
    describe();
}

GraphicBuffer::~GraphicBuffer() {
    if (buffer != nullptr) {
        AHardwareBuffer_release(buffer);
    }
}

void GraphicBuffer::describe() {
    if (buffer == nullptr) {
        return;
    }
    AHardwareBuffer_Desc desc{};
    AHardwareBuffer_describe(buffer, &desc);
    width = static_cast<int32_t>(desc.width);
    height = static_cast<int32_t>(desc.height);
    stride = static_cast<int32_t>(desc.stride);
    format = static_cast<int32_t>(desc.format);
    usage = desc.usage;
    old_usage = static_cast<int32_t>(desc.usage);
    handle = isp::native(buffer);
}

int GraphicBuffer::lockAsync(uint32_t usage, void** data, int fence, int* pixel, int* row) {
    int32_t p = 0, r = 0;
    const int error = buffer == nullptr ? -1 : AHardwareBuffer_lockAndGetInfo(buffer, usage, fence, nullptr, data, &p, &r);
    if (pixel != nullptr) {
        *pixel = p;
    }
    if (row != nullptr) {
        *row = r;
    }
    return error;
}

int GraphicBuffer::lock(uint32_t usage, void** data, int* pixel, int* row) { return lockAsync(usage, data, -1, pixel, row); }

int GraphicBuffer::lockAsyncYCbCr(uint32_t usage, android_ycbcr* out, int fence) {
    AHardwareBuffer_Planes p{};
    const int error = buffer == nullptr ? -1 : AHardwareBuffer_lockPlanes(buffer, usage, fence, nullptr, &p);
    if (error == 0) {
        *out = {p.planes[0].data, p.planes[1].data, p.planes[2].data, p.planes[0].rowStride, p.planes[1].rowStride, p.planes[1].pixelStride, {}};
    }
    return error;
}

int GraphicBuffer::lockYCbCr(uint32_t usage, android_ycbcr* planes) { return lockAsyncYCbCr(usage, planes, -1); }

int GraphicBuffer::unlockAsync(int* fence) { return buffer == nullptr ? -1 : AHardwareBuffer_unlock(buffer, fence); }

int GraphicBuffer::unlock() { return unlockAsync(nullptr); }

void* GraphicBuffer::getNativeBuffer() const { return buffer == nullptr ? nullptr : eglGetNativeClientBufferANDROID(buffer); }
}  // namespace android

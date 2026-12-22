// The interface through which OnePlus's engine asks for the camera's image processor
// (vendor.qti.hardware.camera.offlinecamera, version 2), as its library lays it out in memory.
// Everything happens inside the app, so nothing is ever sent through binder.
#pragma once
#include <android/binder_ibinder.h>
#include <android/binder_status.h>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace ndk {
class SpAIBinder {
  public:
    explicit SpAIBinder(AIBinder* b = nullptr) : binder(b) {}
    SpAIBinder(SpAIBinder&& o) : binder(o.binder) { o.binder = nullptr; }
    ~SpAIBinder() { AIBinder_decStrong(binder); }
    AIBinder* binder;
};

class ScopedAStatus {
  public:
    explicit ScopedAStatus(AStatus* s = nullptr) : status(s) {}
    ScopedAStatus(ScopedAStatus&& o) : status(o.status) { o.status = nullptr; }
    ~ScopedAStatus() { AStatus_delete(status); }
    static ScopedAStatus ok() { return ScopedAStatus(AStatus_newOk()); }
    static ScopedAStatus unsupported() { return ScopedAStatus(AStatus_fromExceptionCode(EX_UNSUPPORTED_OPERATION)); }
    AStatus* status;
};
}  // namespace ndk

namespace aidl::android::hardware::camera::device {
struct CameraMetadata {
    std::vector<uint8_t> metadata;
};

struct NativeHandle {
    std::vector<int32_t> fds;  // owned by the sender
    std::vector<int32_t> ints;
};

struct StreamBuffer {
    int32_t streamId;
    int64_t bufferId;
    NativeHandle buffer;
    int32_t status;
    NativeHandle acquireFence;
    NativeHandle releaseFence;
};
static_assert(sizeof(StreamBuffer) == 168);

struct Stream {
    int32_t id;
    int32_t type;  // 0 output, 1 input
    int32_t width;
    int32_t height;
    int32_t format;
    int64_t usage;
    int32_t dataSpace;
    int32_t rotation;
    std::string physicalCameraId;
    int32_t bufferSize;
    int32_t groupId;
    std::vector<int32_t> sensorPixelModesUsed;
    int64_t dynamicRangeProfile;
    int64_t useCase;
    int32_t colorSpace;
};
static_assert(sizeof(Stream) == 120);

struct NotifyMsg;
}  // namespace aidl::android::hardware::camera::device

namespace aidl::vendor::qti::hardware::camera::offlinecamera {
using android::hardware::camera::device::CameraMetadata;
using android::hardware::camera::device::NotifyMsg;
using android::hardware::camera::device::Stream;
using android::hardware::camera::device::StreamBuffer;

struct OfflineFrameInfo {
    std::vector<StreamBuffer> buffers;
    int32_t partialResult;
    CameraMetadata metadata;
};
static_assert(sizeof(OfflineFrameInfo) == 0x38);

struct OfflineRequestInfo {
    int32_t id;
    std::vector<OfflineFrameInfo> inputs;
    OfflineFrameInfo output;
};
static_assert(sizeof(OfflineRequestInfo) == 0x58);

struct OfflineCaptureResult {
    int32_t id;
    OfflineFrameInfo output;
    OfflineFrameInfo input;
};
static_assert(sizeof(OfflineCaptureResult) == 0x78);

struct OfflineSessionConfigureInfo {
    std::string client;
    std::vector<Stream> streams;
    int32_t mode;
    CameraMetadata parameters;
    int32_t extra;
};
static_assert(sizeof(OfflineSessionConfigureInfo) == 0x58);

struct OfflineFlushInfo;
struct OfflineBufferRequest;
struct OfflineStreamBufferRet;

// the virtual functions that every interface starts with, in the library's order
class Interface {
  public:
    virtual ~Interface() = default;
    virtual ndk::SpAIBinder asBinder() = 0;
    virtual bool isRemote() = 0;
    virtual binder_status_t dump(int fd, const char** args, uint32_t count) = 0;
    virtual binder_status_t handleShellCommand(int in, int out, int err, const char** args, uint32_t count) = 0;
};

class IOfflineCameraCallback : public Interface {
  public:
    virtual ndk::ScopedAStatus notify(const std::vector<NotifyMsg>& messages) = 0;
    virtual ndk::ScopedAStatus processCaptureResult(const std::vector<OfflineCaptureResult>& results) = 0;
    virtual ndk::ScopedAStatus requestStreamBuffers(const std::vector<OfflineBufferRequest>& requests,
                                                    std::vector<OfflineStreamBufferRet>* out, int32_t* status) = 0;
    virtual ndk::ScopedAStatus returnStreamBuffers(const std::vector<StreamBuffer>& buffers) = 0;
    virtual ndk::ScopedAStatus getInterfaceVersion(int32_t* version) = 0;
    virtual ndk::ScopedAStatus getInterfaceHash(std::string* hash) = 0;
};

class IOfflineCameraSession : public Interface {
  public:
    virtual ndk::ScopedAStatus configureOfflineSession(const OfflineSessionConfigureInfo& info) = 0;
    virtual ndk::ScopedAStatus processOfflineRequest(const std::vector<OfflineRequestInfo>& requests, int32_t* number) = 0;
    virtual ndk::ScopedAStatus closeOfflineSession() = 0;
    virtual ndk::ScopedAStatus OfflineSessionFlush(const OfflineFlushInfo& info) = 0;
    virtual ndk::ScopedAStatus OfflineSessionDump() = 0;
    virtual ndk::ScopedAStatus getInterfaceVersion(int32_t* version) = 0;
    virtual ndk::ScopedAStatus getInterfaceHash(std::string* hash) = 0;
};

class IOfflineCameraService : public Interface {
  public:
    __attribute__((visibility("default"))) static std::shared_ptr<IOfflineCameraService> fromBinder(const ndk::SpAIBinder& binder);
    virtual ndk::ScopedAStatus getSupportedOpModes(std::vector<int32_t>* modes) = 0;
    virtual ndk::ScopedAStatus registerClient(int32_t id, const std::shared_ptr<IOfflineCameraCallback>& client) = 0;
    virtual ndk::ScopedAStatus unRegisterClient(int32_t id) = 0;
    virtual ndk::ScopedAStatus openOfflineSeesion(const std::string& name,
                                                  const std::shared_ptr<IOfflineCameraCallback>& client,
                                                  std::shared_ptr<IOfflineCameraSession>* session) = 0;
    virtual ndk::ScopedAStatus GetOfflineStaticCaps(CameraMetadata* caps) = 0;
    virtual ndk::ScopedAStatus getInterfaceVersion(int32_t* version) = 0;
    virtual ndk::ScopedAStatus getInterfaceHash(std::string* hash) = 0;
};
}  // namespace aidl::vendor::qti::hardware::camera::offlinecamera

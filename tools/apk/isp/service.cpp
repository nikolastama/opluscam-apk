// The app's own image processor, in place of the camera service that Android keeps for the system's
// camera app. OnePlus's engine (libAlgoProcess.so) calls it through the same interface.
#include "offline.h"

#include <algorithm>
#include <android/log.h>
#include <condition_variable>
#include <deque>
#include <dlfcn.h>
#include <fcntl.h>
#include <mutex>
#include <string_view>
#include <thread>
#include <unistd.h>

#include "develop.h"

namespace {
using namespace aidl::vendor::qti::hardware::camera::offlinecamera;
using aidl::android::hardware::camera::device::NativeHandle;
using ndk::ScopedAStatus;

constexpr std::string_view SERVICE = "vendor.qti.hardware.camera.offlinecamera.IOfflineCameraService/default";

template <class T>
class Local : public T {
  public:
    ndk::SpAIBinder asBinder() override { return ndk::SpAIBinder(); }
    bool isRemote() override { return false; }
    binder_status_t dump(int, const char**, uint32_t) override { return STATUS_OK; }
    binder_status_t handleShellCommand(int, int, int, const char**, uint32_t) override { return STATUS_OK; }
    ScopedAStatus getInterfaceVersion(int32_t* version) override {
        *version = 2;
        return ScopedAStatus::ok();
    }
    ScopedAStatus getInterfaceHash(std::string* hash) override {
        *hash = "local";
        return ScopedAStatus::ok();
    }
};

/** the engine's requests of one kind, done one after another on a thread of their own */
class Worker {
  public:
    Worker(std::string name, std::shared_ptr<IOfflineCameraCallback> client) : name(std::move(name)), client(std::move(client)) {}

    void configure(const OfflineSessionConfigureInfo& info) {
        std::lock_guard l(lock);
        config = std::make_shared<OfflineSessionConfigureInfo>(info);
    }

    /** the number of the last request, which the engine then finds in the result; -1 without a configuration */
    int32_t add(const std::vector<OfflineRequestInfo>& requests) {
        std::lock_guard l(lock);
        int32_t number = -1;
        for (const auto& request : requests) {
            if (config == nullptr || closed) {
                break;
            }
            jobs.push_back({config, request, request});
            each(jobs.back().request, [](StreamBuffer& b) { own(b.buffer); });
            if (request.id < 0) {
                jobs.back().request.id = next++;
            }
            number = jobs.back().request.id;
        }
        changed.notify_one();
        return number;
    }

    /** the thread ends when all requests are done */
    void stop() {
        std::lock_guard l(lock);
        closed = true;
        changed.notify_one();
    }

    void work() {
        std::unique_lock l(lock);
        while (true) {
            changed.wait(l, [this] { return closed || !jobs.empty(); });
            if (jobs.empty()) {
                return;
            }
            Job job = std::move(jobs.front());
            jobs.pop_front();
            l.unlock();
            std::vector<OfflineCaptureResult> results(1);
            results[0].id = job.request.id;
            results[0].output.partialResult = 1;
            const bool done = isp::develop(name, *job.config, job.request, folder(), results[0].output.metadata);
            each(job.request, [](const StreamBuffer& b) { std::for_each(b.buffer.fds.begin(), b.buffer.fds.end(), close); });
            for (auto& frame : job.original.inputs) {
                results[0].input.buffers.insert(results[0].input.buffers.end(), frame.buffers.begin(), frame.buffers.end());
            }
            results[0].output.buffers = std::move(job.original.output.buffers);
            if (!done) {
                __android_log_print(ANDROID_LOG_WARN, "OplusCamPort", "%s: request %d failed", name.c_str(), job.request.id);
                for (auto& b : results[0].output.buffers) {
                    b.status = 1;  // BufferStatus.ERROR
                }
            }
            client->processCaptureResult(results);
            l.lock();
        }
    }

  private:
    struct Job {
        std::shared_ptr<OfflineSessionConfigureInfo> config;
        OfflineRequestInfo request;
        OfflineRequestInfo original;  // the engine finds its request by comparing the buffers
    };

    /** the sender may close its file descriptors as soon as it has sent the request */
    static void own(NativeHandle& handle) {
        for (int32_t& fd : handle.fds) {
            fd = fcntl(fd, F_DUPFD_CLOEXEC, 0);
        }
    }

    template <class F>
    static void each(OfflineRequestInfo& request, F f) {
        for (auto& frame : request.inputs) {
            std::for_each(frame.buffers.begin(), frame.buffers.end(), f);
        }
        std::for_each(request.output.buffers.begin(), request.output.buffers.end(), f);
    }

    /** /proc/self/fd/0/var, see FOLDERS in native.py */
    static std::string folder() { return "/proc/self/fd/0/var"; }

    const std::string name;
    const std::shared_ptr<IOfflineCameraCallback> client;
    std::mutex lock;
    std::condition_variable changed;
    std::shared_ptr<OfflineSessionConfigureInfo> config;
    std::deque<Job> jobs;
    int32_t next = 0;
    bool closed = false;
};

class Session : public Local<IOfflineCameraSession> {
  public:
    Session(const std::string& name, const std::shared_ptr<IOfflineCameraCallback>& client)
        : worker(std::make_shared<Worker>(name, client)), thread([w = worker] { w->work(); }) {}

    ~Session() override {
        worker->stop();
        if (thread.get_id() == std::this_thread::get_id()) {
            thread.detach();  // the engine let go of the session while it got a result
        } else {
            thread.join();
        }
    }

    ScopedAStatus configureOfflineSession(const OfflineSessionConfigureInfo& info) override {
        worker->configure(info);
        return ScopedAStatus::ok();
    }
    ScopedAStatus processOfflineRequest(const std::vector<OfflineRequestInfo>& requests, int32_t* number) override {
        *number = worker->add(requests);
        return *number < 0 ? ScopedAStatus::unsupported() : ScopedAStatus::ok();
    }
    ScopedAStatus closeOfflineSession() override {
        worker->stop();
        return ScopedAStatus::ok();
    }
    ScopedAStatus OfflineSessionFlush(const OfflineFlushInfo&) override { return ScopedAStatus::ok(); }
    ScopedAStatus OfflineSessionDump() override { return ScopedAStatus::ok(); }

  private:
    const std::shared_ptr<Worker> worker;
    std::thread thread;
};

class Service : public Local<IOfflineCameraService> {
  public:
    ScopedAStatus getSupportedOpModes(std::vector<int32_t>* modes) override {
        *modes = {0, 2};  // raw to picture, picture to picture
        return ScopedAStatus::ok();
    }
    ScopedAStatus registerClient(int32_t, const std::shared_ptr<IOfflineCameraCallback>&) override { return ScopedAStatus::ok(); }
    ScopedAStatus unRegisterClient(int32_t) override { return ScopedAStatus::ok(); }
    ScopedAStatus openOfflineSeesion(const std::string& name, const std::shared_ptr<IOfflineCameraCallback>& client,
                                     std::shared_ptr<IOfflineCameraSession>* session) override {
        *session = std::make_shared<Session>(name, client);
        return ScopedAStatus::ok();
    }
    ScopedAStatus GetOfflineStaticCaps(CameraMetadata*) override { return ScopedAStatus::unsupported(); }
};

/** stands for the service where the engine wants a binder: it only counts and checks it */
AIBinder* binder() {
    static AIBinder_Class* kind = AIBinder_Class_define(
            "dev.opluscam.isp", [](void* p) { return p; }, [](void*) {},
            [](AIBinder*, transaction_code_t, const AParcel*, AParcel*) -> binder_status_t { return STATUS_UNKNOWN_TRANSACTION; });
    static AIBinder* one = AIBinder_new(kind, nullptr);
    AIBinder_incStrong(one);
    return one;
}

AIBinder* find(const char* function, const char* name) {
    if (name == SERVICE) {
        return binder();
    }
    auto real = reinterpret_cast<AIBinder* (*)(const char*)>(dlsym(dlopen("libbinder_ndk.so", RTLD_NOW), function));
    return real == nullptr ? nullptr : real(name);
}
}  // namespace

std::shared_ptr<IOfflineCameraService> IOfflineCameraService::fromBinder(const ndk::SpAIBinder&) {
    static std::shared_ptr<IOfflineCameraService> service = std::make_shared<Service>();
    return service;
}

// The engine only checks that there is a mapper. It would use it for the memory of buffers that the service
// allocates, and this one allocates none.
namespace vendor::qti::hardware::camera::offlinecamera::implementation {
struct OfflineCameraClient {
    __attribute__((visibility("default"))) static void* OfflineCameraClientGetMapperInstance();
};
void* OfflineCameraClient::OfflineCameraClientGetMapperInstance() {
    static void* const none[32] = {};
    return const_cast<void**>(none);
}
}  // namespace vendor::qti::hardware::camera::offlinecamera::implementation

namespace android {
struct AlgoProcessData;
/** the engine encodes JPEG files itself */
__attribute__((visibility("default"))) bool isHWJpegCodec(AlgoProcessData*, int) { return false; }
}  // namespace android

// the engine's library finds these before the ones of libbinder_ndk.so
extern "C" {
__attribute__((visibility("default"))) AIBinder* AServiceManager_checkService(const char* name) {
    return find("AServiceManager_checkService", name);
}
__attribute__((visibility("default"))) AIBinder* AServiceManager_waitForService(const char* name) {
    return find("AServiceManager_waitForService", name);
}
}

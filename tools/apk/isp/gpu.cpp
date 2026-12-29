#include "gpu.h"

#include <android/log.h>
#include <dlfcn.h>
#include <fstream>
#include <functional>
#include <string_view>

#define LOG(...) __android_log_print(ANDROID_LOG_WARN, "OplusCamPort", __VA_ARGS__)

namespace isp {
namespace {
// the parts of OpenCL that are used here
using Id = void*;
constexpr uint64_t DEVICE_GPU = 1 << 2, READ_WRITE = 1;
constexpr uint32_t PROGRAM_BINARY_SIZES = 0x1165, PROGRAM_BINARIES = 0x1166, PROGRAM_BUILD_LOG = 0x1183;
constexpr const char* OPTIONS = "-cl-std=CL2.0 -cl-fast-relaxed-math";

struct Functions {
    int (*clGetPlatformIDs)(uint32_t, Id*, uint32_t*);
    int (*clGetDeviceIDs)(Id, uint64_t, uint32_t, Id*, uint32_t*);
    Id (*clCreateContext)(const intptr_t*, uint32_t, const Id*, void*, void*, int*);
    Id (*clCreateCommandQueueWithProperties)(Id, Id, const uint64_t*, int*);
    Id (*clCreateProgramWithSource)(Id, uint32_t, const char**, const size_t*, int*);
    Id (*clCreateProgramWithBinary)(Id, uint32_t, const Id*, const size_t*, const unsigned char**, int*, int*);
    int (*clBuildProgram)(Id, uint32_t, const Id*, const char*, void*, void*);
    int (*clGetProgramBuildInfo)(Id, Id, uint32_t, size_t, void*, size_t*);
    int (*clGetProgramInfo)(Id, uint32_t, size_t, void*, size_t*);
    Id (*clCreateKernel)(Id, const char*, int*);
    int (*clSetKernelArg)(Id, uint32_t, size_t, const void*);
    Id (*clCreateBuffer)(Id, uint64_t, size_t, void*, int*);
    int (*clEnqueueWriteBuffer)(Id, Id, uint32_t, size_t, size_t, const void*, uint32_t, const Id*, Id*);
    int (*clEnqueueReadBuffer)(Id, Id, uint32_t, size_t, size_t, void*, uint32_t, const Id*, Id*);
    int (*clEnqueueNDRangeKernel)(Id, Id, uint32_t, const size_t*, const size_t*, const size_t*, uint32_t, const Id*, Id*);
    int (*clFinish)(Id);
    int (*clReleaseMemObject)(Id);
    int (*clReleaseKernel)(Id);
    int (*clReleaseProgram)(Id);
    int (*clReleaseCommandQueue)(Id);
    int (*clReleaseContext)(Id);
} cl;

bool load() {
    static const bool loaded = [] {
        void* library = dlopen("libOpenCL.so", RTLD_NOW | RTLD_LOCAL);
        bool all = library != nullptr;
#define FIND(name) all = all && (cl.name = reinterpret_cast<decltype(cl.name)>(dlsym(library, #name))) != nullptr
        FIND(clGetPlatformIDs);
        FIND(clGetDeviceIDs);
        FIND(clCreateContext);
        FIND(clCreateCommandQueueWithProperties);
        FIND(clCreateProgramWithSource);
        FIND(clCreateProgramWithBinary);
        FIND(clBuildProgram);
        FIND(clGetProgramBuildInfo);
        FIND(clGetProgramInfo);
        FIND(clCreateKernel);
        FIND(clSetKernelArg);
        FIND(clCreateBuffer);
        FIND(clEnqueueWriteBuffer);
        FIND(clEnqueueReadBuffer);
        FIND(clEnqueueNDRangeKernel);
        FIND(clFinish);
        FIND(clReleaseMemObject);
        FIND(clReleaseKernel);
        FIND(clReleaseProgram);
        FIND(clReleaseCommandQueue);
        FIND(clReleaseContext);
#undef FIND
        return all;
    }();
    return loaded;
}
}  // namespace

Gpu::Buffer::Buffer(Gpu& gpu, size_t size) : size(size), gpu(&gpu) {
    int error = 0;
    memory = gpu.ready() ? cl.clCreateBuffer(gpu.context, READ_WRITE, size, nullptr, &error) : nullptr;
    gpu.error |= memory == nullptr ? -1 : error;
}

Gpu::Buffer& Gpu::Buffer::operator=(Buffer&& o) noexcept {
    std::swap(memory, o.memory);
    std::swap(size, o.size);
    std::swap(gpu, o.gpu);
    return *this;
}

Gpu::Buffer::~Buffer() {
    if (memory != nullptr) {
        cl.clReleaseMemObject(memory);
    }
}

Gpu::Gpu(const char* source, size_t length, const std::string& cache) {
    void* platform = nullptr;
    int e = -1;
    if (!load() || cl.clGetPlatformIDs(1, &platform, nullptr) != 0 ||
        cl.clGetDeviceIDs(platform, DEVICE_GPU, 1, &device, nullptr) != 0) {
        LOG("no OpenCL");
        return;
    }
    context = cl.clCreateContext(nullptr, 1, &device, nullptr, nullptr, &e);
    if (context != nullptr && build(source, length, cache)) {
        queue = cl.clCreateCommandQueueWithProperties(context, device, nullptr, &e);
    }
}

Gpu::~Gpu() {
    for (auto& [name, kernel] : kernels) {
        cl.clReleaseKernel(kernel);
    }
    if (program != nullptr) {
        cl.clReleaseProgram(program);
    }
    if (queue != nullptr) {
        cl.clReleaseCommandQueue(queue);
    }
    if (context != nullptr) {
        cl.clReleaseContext(context);
    }
}

bool Gpu::build(const char* source, size_t length, const std::string& cache) {
    const uint64_t key = std::hash<std::string_view>()(std::string_view(source, length));
    int e = 0, status = 0;
    if (std::ifstream in(cache, std::ios::binary); in) {
        uint64_t saved = 0;
        in.read(reinterpret_cast<char*>(&saved), sizeof(saved));
        std::string binary((std::istreambuf_iterator<char>(in)), {});
        const size_t size = binary.size();
        auto data = reinterpret_cast<const unsigned char*>(binary.data());
        if (saved == key && size > 0) {
            program = cl.clCreateProgramWithBinary(context, 1, &device, &size, &data, &status, &e);
            // fails after an update of the GPU's driver
            if (program != nullptr && status == 0 && cl.clBuildProgram(program, 1, &device, OPTIONS, nullptr, nullptr) == 0) {
                return true;
            }
        }
    }
    program = cl.clCreateProgramWithSource(context, 1, &source, &length, &e);
    if (program == nullptr || cl.clBuildProgram(program, 1, &device, OPTIONS, nullptr, nullptr) != 0) {
        char text[2000] = "";
        if (program != nullptr) {
            cl.clGetProgramBuildInfo(program, device, PROGRAM_BUILD_LOG, sizeof(text) - 1, text, nullptr);
        }
        LOG("can't compile the GPU programs: %d %s", e, text);
        return false;
    }
    size_t size = 0;
    cl.clGetProgramInfo(program, PROGRAM_BINARY_SIZES, sizeof(size), &size, nullptr);
    std::vector<unsigned char> binary(size);
    unsigned char* data = binary.data();
    if (size > 0 && cl.clGetProgramInfo(program, PROGRAM_BINARIES, sizeof(data), &data, nullptr) == 0) {
        // complete or not at all, even if the app is stopped now
        const std::string part = cache + ".new";
        std::ofstream out(part, std::ios::binary);
        out.write(reinterpret_cast<const char*>(&key), sizeof(key));
        out.write(reinterpret_cast<const char*>(data), static_cast<std::streamsize>(size));
        out.close();
        if (out) {
            rename(part.c_str(), cache.c_str());
        }
    }
    return true;
}

void Gpu::write(const Buffer& to, const void* from, size_t size) {
    error |= to.memory == nullptr ? -1 : cl.clEnqueueWriteBuffer(queue, to.memory, 1, 0, size, from, 0, nullptr, nullptr);
}

void Gpu::read(const Buffer& from, void* to, size_t size) {
    error |= from.memory == nullptr ? -1 : cl.clEnqueueReadBuffer(queue, from.memory, 1, 0, size, to, 0, nullptr, nullptr);
}

bool Gpu::run(const char* name, size_t width, size_t height, std::initializer_list<Arg> args) {
    void* kernel = nullptr;
    for (auto& [known, k] : kernels) {
        if (known == name) {
            kernel = k;
        }
    }
    int e = 0;
    if (kernel == nullptr && error == 0) {
        kernel = cl.clCreateKernel(program, name, &e);
        kernels.emplace_back(name, kernel);
    }
    uint32_t i = 0;
    for (const Arg& arg : args) {
        e = e != 0 ? e : cl.clSetKernelArg(kernel, i++, arg.size, arg.data);
    }
    const size_t range[2] = {width, height};
    e = e != 0 || error != 0 ? e : cl.clEnqueueNDRangeKernel(queue, kernel, 2, nullptr, range, nullptr, 0, nullptr, nullptr);
    if (e != 0) {
        LOG("GPU: %s fails with %d at argument %u", name, e, i);
        error = e;
    }
    return error == 0;
}

bool Gpu::failed() {
    const int e = ready() ? cl.clFinish(queue) | error : -1;
    error = 0;
    return e != 0;
}
}  // namespace isp

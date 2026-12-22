// The phone's GPU, through Android's public libOpenCL.so (there are no headers for it in the NDK).
#pragma once
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace isp {
class Gpu {
  public:
    /** memory of the GPU, given back with the object */
    class Buffer {
      public:
        Buffer() = default;
        Buffer(Gpu& gpu, size_t size);
        Buffer(Buffer&& o) noexcept { *this = static_cast<Buffer&&>(o); }
        Buffer& operator=(Buffer&& o) noexcept;
        ~Buffer();
        void* memory = nullptr;
        size_t size = 0;

      private:
        Gpu* gpu = nullptr;
    };

    struct Arg {
        template <class T>
        Arg(const T& value) : data(&value), size(sizeof(T)) {}
        Arg(const Buffer& b) : data(&b.memory), size(sizeof(void*)) {}
        const void* data;
        size_t size;
    };

    /** compiles `source`, or takes the compiled program from `cache` if it is of the same source */
    Gpu(const char* source, size_t length, const std::string& cache);
    ~Gpu();
    bool ready() const { return queue != nullptr; }
    void write(const Buffer& to, const void* from, size_t size);
    void read(const Buffer& from, void* to, size_t size);
    /** a kernel for each of width x height; false after any failure since the last call of failed() */
    bool run(const char* kernel, size_t width, size_t height, std::initializer_list<Arg> args);
    /** waits for everything; whether something failed */
    bool failed();

  private:
    bool build(const char* source, size_t length, const std::string& cache);
    void* library = nullptr;
    void* device = nullptr;
    void* context = nullptr;
    void* queue = nullptr;
    void* program = nullptr;
    std::vector<std::pair<std::string, void*>> kernels;
    int error = 0;
};
}  // namespace isp

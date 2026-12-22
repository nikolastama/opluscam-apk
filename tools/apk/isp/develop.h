#pragma once
#include "offline.h"

namespace isp {
/**
 * Does one request: from its input buffers to its output buffers. `result` gets the values of the frame.
 * `folder` is where compiled GPU programs stay.
 */
bool develop(const std::string& client, const aidl::vendor::qti::hardware::camera::offlinecamera::OfflineSessionConfigureInfo& config,
             const aidl::vendor::qti::hardware::camera::offlinecamera::OfflineRequestInfo& request, const std::string& folder,
             aidl::android::hardware::camera::device::CameraMetadata& result);
}  // namespace isp

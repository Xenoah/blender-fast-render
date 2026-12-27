// SPDX-License-Identifier: MIT
// Optional, independent C interface. Requires a separately supplied NVIDIA DLSS SDK.
// One host-serialized session owns one offscreen Vulkan device and DLSS SR history.
#ifdef _WIN32
#define NOMINMAX
#define ASTRA_API extern "C" __declspec(dllexport)
#else
#define ASTRA_API extern "C" __attribute__((visibility("default")))
#endif
#include <vulkan/vulkan.h>
#include <nvsdk_ngx_vk.h>
#include <nvsdk_ngx_helpers.h>
#include <nvsdk_ngx_helpers_vk.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using u32 = uint32_t;
using Error = std::runtime_error;
void vk(VkResult result, const char* stage) {
    if (result != VK_SUCCESS) throw Error(std::string(stage) + " Vulkan status " + std::to_string(result));
}
void ngx(NVSDK_NGX_Result result, const char* stage) {
    if (result != NVSDK_NGX_Result_Success) {
        char code[32]{};
        std::snprintf(code, sizeof code, " NGX status 0x%08x", static_cast<unsigned>(result));
        throw Error(std::string(stage) + code);
    }
}
constexpr auto mode = NVSDK_NGX_PerfQuality_Value_MaxPerf;
constexpr VkImageSubresourceRange color_range{VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};

struct Image {
    VkImage image{};
    VkDeviceMemory memory{};
    VkImageView view{};
    NVSDK_NGX_Resource_VK resource{};
    VkBufferImageCopy copy{};
    VkDeviceSize bytes{};
};

struct Session {
    std::wstring runtime, cache;
    const wchar_t* paths[1]{};
    NVSDK_NGX_FeatureCommonInfo common{};
    NVSDK_NGX_FeatureDiscoveryInfo info{};
    VkInstance instance{};
    VkPhysicalDevice gpu{};
    VkDevice device{};
    VkQueue queue{};
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkBuffer staging{};
    VkDeviceMemory transfer{};
    unsigned char* host{};
    NVSDK_NGX_Parameter* caps{};
    NVSDK_NGX_Handle* feature{};
    bool initialized = false, first = true;
    Image images[4]{};
    u32 w{}, h{};
    VkDeviceSize total{};

    ~Session() {
        if (device) {
            vkDeviceWaitIdle(device);
            if (feature) NVSDK_NGX_VULKAN_ReleaseFeature(feature);
            if (caps) NVSDK_NGX_VULKAN_DestroyParameters(caps);
            if (initialized) NVSDK_NGX_VULKAN_Shutdown1(device);
            if (pool) vkDestroyCommandPool(device, pool, nullptr);
            for (auto& im : images) {
                if (im.view) vkDestroyImageView(device, im.view, nullptr);
                if (im.image) vkDestroyImage(device, im.image, nullptr);
                if (im.memory) vkFreeMemory(device, im.memory, nullptr);
            }
            if (host) vkUnmapMemory(device, transfer);
            if (staging) vkDestroyBuffer(device, staging, nullptr);
            if (transfer) vkFreeMemory(device, transfer, nullptr);
            vkDestroyDevice(device, nullptr);
        }
        if (instance) vkDestroyInstance(instance, nullptr);
    }

    std::vector<const char*> extensions(bool for_gpu) {
        u32 need = 0, count = 0;
        VkExtensionProperties* requested = nullptr;
        if (for_gpu)
            ngx(NVSDK_NGX_VULKAN_GetFeatureDeviceExtensionRequirements(
                    instance, gpu, &info, &need, &requested), "device extensions");
        else
            ngx(NVSDK_NGX_VULKAN_GetFeatureInstanceExtensionRequirements(
                    &info, &need, &requested), "instance extensions");
        auto list = [&](VkExtensionProperties* dst) {
            vk(for_gpu ? vkEnumerateDeviceExtensionProperties(gpu, nullptr, &count, dst)
                       : vkEnumerateInstanceExtensionProperties(nullptr, &count, dst), "enumerate extensions");
        };
        list(nullptr);
        std::vector<VkExtensionProperties> have(count);
        list(have.data());
        std::vector<const char*> names;
        for (u32 i = 0; i < need; ++i) {
            const char* ext = requested[i].extensionName;
            if (std::none_of(have.begin(), have.end(), [&](const auto& p) {
                    return std::strcmp(ext, p.extensionName) == 0; }))
                throw Error(std::string("Missing Vulkan extension ") + ext);
            names.push_back(ext);
        }
        return names;
    }

    void setup(const unsigned char* uuid) {
        paths[0] = runtime.c_str();
        common.PathListInfo.Path = paths;
        common.PathListInfo.Length = 1;
        info.SDKVersion = NVSDK_NGX_Version_API;
        info.FeatureID = NVSDK_NGX_Feature_SuperSampling;
        info.Identifier.IdentifierType = NVSDK_NGX_Application_Identifier_Type_Project_Id;
        auto& project = info.Identifier.v.ProjectDesc;
        project.ProjectId = ASTRA_NGX_PROJECT_ID;
        project.EngineType = NVSDK_NGX_ENGINE_TYPE_CUSTOM;
        project.EngineVersion = "6.3";
        info.ApplicationDataPath = cache.c_str();
        info.FeatureInfo = &common;
        auto inst_exts = extensions(false);
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName = "Astra Ultra";
        app.apiVersion = VK_API_VERSION_1_2;
        VkInstanceCreateInfo ic{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        ic.pApplicationInfo = &app;
        ic.enabledExtensionCount = static_cast<u32>(inst_exts.size());
        ic.ppEnabledExtensionNames = inst_exts.data();
        vk(vkCreateInstance(&ic, nullptr, &instance), "instance");
        u32 count = 0;
        vk(vkEnumeratePhysicalDevices(instance, &count, nullptr), "adapter count");
        std::vector<VkPhysicalDevice> devices(count);
        vk(vkEnumeratePhysicalDevices(instance, &count, devices.data()), "adapters");
        for (auto candidate : devices) {
            VkPhysicalDeviceIDProperties id{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ID_PROPERTIES};
            VkPhysicalDeviceProperties2 props{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
            props.pNext = &id;
            vkGetPhysicalDeviceProperties2(candidate, &props);
            if (props.properties.vendorID != 0x10de || props.properties.apiVersion < app.apiVersion ||
                props.properties.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU ||
                (uuid && std::memcmp(id.deviceUUID, uuid, VK_UUID_SIZE))) continue;
            gpu = candidate;
            break;
        }
        if (!gpu) throw Error("Matching NVIDIA Vulkan 1.2 device not found");
        NVSDK_NGX_FeatureRequirement requirements{};
        ngx(NVSDK_NGX_VULKAN_GetFeatureRequirements(instance, gpu, &info, &requirements), "DLSS SR requirements");
        if (requirements.FeatureSupported != NVSDK_NGX_FeatureSupportResult_Supported)
            throw Error("DLSS SR unsupported on this adapter, OS or driver (NGX flags " +
                        std::to_string(static_cast<u32>(requirements.FeatureSupported)) + ")");
        auto dev_exts = extensions(true);
        vkGetPhysicalDeviceQueueFamilyProperties(gpu, &count, nullptr);
        std::vector<VkQueueFamilyProperties> families(count);
        vkGetPhysicalDeviceQueueFamilyProperties(gpu, &count, families.data());
        u32 family = 0;
        constexpr auto flags = VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT;
        while (family < count && (families[family].queueFlags & flags) != flags) ++family;
        if (family == count) throw Error("No graphics + compute queue");
        float priority = 1.f;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex = family;
        qi.queueCount = 1;
        qi.pQueuePriorities = &priority;
        VkPhysicalDeviceFeatures2 supported{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2};
        VkPhysicalDeviceVulkan12Features extra{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
        supported.pNext = &extra;
        vkGetPhysicalDeviceFeatures2(gpu, &supported);
        VkPhysicalDeviceVulkan12Features enabled{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
        enabled.shaderFloat16 = extra.shaderFloat16;
        VkDeviceCreateInfo dc{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        dc.pNext = &enabled;
        dc.pEnabledFeatures = &supported.features;
        dc.queueCreateInfoCount = 1;
        dc.pQueueCreateInfos = &qi;
        dc.enabledExtensionCount = static_cast<u32>(dev_exts.size());
        dc.ppEnabledExtensionNames = dev_exts.data();
        vk(vkCreateDevice(gpu, &dc, nullptr, &device), "device");
        vkGetDeviceQueue(device, family, 0, &queue);
        VkCommandPoolCreateInfo pc{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pc.queueFamilyIndex = family;
        vk(vkCreateCommandPool(device, &pc, nullptr, &pool), "command pool");
        VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ai.commandPool = pool;
        ai.commandBufferCount = 1;
        ai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        vk(vkAllocateCommandBuffers(device, &ai, &cmd), "command buffer");

        ngx(NVSDK_NGX_VULKAN_Init_with_ProjectID(project.ProjectId, project.EngineType,
            project.EngineVersion, cache.c_str(), instance, gpu, device, vkGetInstanceProcAddr,
            vkGetDeviceProcAddr, &common, info.SDKVersion), "init");
        initialized = true;
        ngx(NVSDK_NGX_VULKAN_GetCapabilityParameters(&caps), "capabilities");
        int available = 0, obsolete = 0;
        if (NVSDK_NGX_Parameter_GetI(caps, NVSDK_NGX_Parameter_SuperSampling_NeedsUpdatedDriver,
                                   &obsolete) == NVSDK_NGX_Result_Success && obsolete)
            throw Error("NGX requires a newer NVIDIA driver");
        ngx(NVSDK_NGX_Parameter_GetI(caps, NVSDK_NGX_Parameter_SuperSampling_Available, &available),
            "DLSS SR availability");
        if (!available) throw Error("NGX reports DLSS Super Resolution unavailable");
        u32 ow{}, oh{}, hiw{}, hih{}, low{}, loh{};
        float sharp{};
        ngx(NGX_DLSS_GET_OPTIMAL_SETTINGS(caps, 2*w, 2*h, mode, &ow, &oh,
                                         &hiw, &hih, &low, &loh, &sharp), "Performance dimensions");
        if (ow != w || oh != h)
            throw Error("NGX Performance optimal input differs from half-size: " +
                        std::to_string(ow) + "x" + std::to_string(oh));
    }

    void allocate(VkMemoryRequirements req, VkMemoryPropertyFlags flags, VkDeviceMemory& dst) {
        VkPhysicalDeviceMemoryProperties props{};
        vkGetPhysicalDeviceMemoryProperties(gpu, &props);
        for (u32 i = 0; i < props.memoryTypeCount; ++i) {
            if ((req.memoryTypeBits & (1u << i)) && (props.memoryTypes[i].propertyFlags & flags) == flags) {
                VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
                ai.allocationSize = req.size;
                ai.memoryTypeIndex = i;
                vk(vkAllocateMemory(device, &ai, nullptr, &dst), "memory");
                return;
            }
        }
        throw Error("No compatible Vulkan memory type");
    }

    void image(Image& im, VkFormat format, u32 stride, bool output = false) {
        VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ci.imageType = VK_IMAGE_TYPE_2D;
        ci.format = format;
        ci.extent = {output ? w * 2 : w, output ? h * 2 : h, 1};
        ci.mipLevels = ci.arrayLayers = 1;
        ci.samples = VK_SAMPLE_COUNT_1_BIT;
        ci.tiling = VK_IMAGE_TILING_OPTIMAL;
        ci.usage = output ? VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_STORAGE_BIT
                          : VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;
        vk(vkCreateImage(device, &ci, nullptr, &im.image), "texture");
        VkMemoryRequirements req{};
        vkGetImageMemoryRequirements(device, im.image, &req);
        allocate(req, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, im.memory);
        vk(vkBindImageMemory(device, im.image, im.memory, 0), "bind texture");
        VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vi.image = im.image;
        vi.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vi.format = format;
        vi.subresourceRange = color_range;
        vk(vkCreateImageView(device, &vi, nullptr, &im.view), "image view");
        im.resource = NVSDK_NGX_Create_ImageView_Resource_VK(im.view, im.image, color_range, format,
                                    ci.extent.width, ci.extent.height, output);
        im.copy.bufferOffset = total;
        im.copy.imageExtent = ci.extent;
        im.copy.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        im.bytes = VkDeviceSize(ci.extent.width) * ci.extent.height * stride;
        total += im.bytes;
    }

    void begin() {
        vk(vkResetCommandPool(device, pool, 0), "reset command pool");
        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        vk(vkBeginCommandBuffer(cmd, &bi), "begin commands");
    }
    void submit() {
        vk(vkEndCommandBuffer(cmd), "end commands");
        VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        si.commandBufferCount = 1;
        si.pCommandBuffers = &cmd;
        vk(vkQueueSubmit(queue, 1, &si, VK_NULL_HANDLE), "submit");
        vk(vkQueueWaitIdle(queue), "sync");
    }

    void create() {
        image(images[0], VK_FORMAT_R16G16B16A16_SFLOAT, 8);
        image(images[1], VK_FORMAT_R32_SFLOAT, 4);
        image(images[2], VK_FORMAT_R16G16_SFLOAT, 4);
        image(images[3], VK_FORMAT_R16G16B16A16_SFLOAT, 8, true);
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.size = total;
        bi.usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        vk(vkCreateBuffer(device, &bi, nullptr, &staging), "staging");
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device, staging, &req);
        allocate(req, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, transfer);
        vk(vkBindBufferMemory(device, staging, transfer, 0), "bind staging");
        void* mapped = nullptr;
        vk(vkMapMemory(device, transfer, 0, total, 0, &mapped), "map staging");
        host = static_cast<unsigned char*>(mapped);

        NVSDK_NGX_DLSS_Create_Params params{};
        params.Feature.InWidth = w;
        params.Feature.InHeight = h;
        params.Feature.InTargetWidth = 2*w;
        params.Feature.InTargetHeight = 2*h;
        params.Feature.InPerfQualityValue = mode;
        params.InFeatureCreateFlags = NVSDK_NGX_DLSS_Feature_Flags_IsHDR |
            NVSDK_NGX_DLSS_Feature_Flags_AutoExposure | NVSDK_NGX_DLSS_Feature_Flags_MVLowRes;
        begin();
        ngx(NGX_VULKAN_CREATE_DLSS_EXT1(device, cmd, 1, 1, &feature, caps, &params), "create DLSS SR");
        if (!feature) throw Error("NGX returned a null feature");
        submit();
    }

    void transition(Image& im, VkImageLayout from, VkImageLayout to, VkAccessFlags src, VkAccessFlags dst) {
        VkImageMemoryBarrier b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        b.srcAccessMask = src;
        b.dstAccessMask = dst;
        b.oldLayout = from;
        b.newLayout = to;
        b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        b.image = im.image;
        b.subresourceRange = color_range;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                             0, 0, nullptr, 0, nullptr, 1, &b);
    }

    void eval(const void* inputs[], void* output, float dx, float dy, bool reset) {
        begin();
        for (unsigned i = 0; i < 3; ++i) {
            auto& im = images[i];
            std::memcpy(host + im.copy.bufferOffset, inputs[i], im.bytes);
            // All prior commands finished. These inputs are fully overwritten each frame.
            transition(im, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                       0, VK_ACCESS_TRANSFER_WRITE_BIT);
            vkCmdCopyBufferToImage(cmd, staging, im.image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &im.copy);
            transition(im, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                       VK_ACCESS_TRANSFER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT);
        }
        auto& dst = images[3];
        transition(dst, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL, 0, VK_ACCESS_SHADER_WRITE_BIT);
        NVSDK_NGX_VK_DLSS_Eval_Params eval{};
        eval.Feature.pInColor = &images[0].resource;
        eval.pInDepth = &images[1].resource;
        eval.pInMotionVectors = &images[2].resource;
        eval.Feature.pInOutput = &dst.resource;
        eval.InJitterOffsetX = dx;
        eval.InJitterOffsetY = dy;
        eval.InMVScaleX = eval.InMVScaleY = 1.f;
        eval.InPreExposure = eval.InExposureScale = 1.f;
        eval.InRenderSubrectDimensions = {w, h};
        eval.InReset = first || reset;
        ngx(NGX_VULKAN_EVALUATE_DLSS_EXT(cmd, feature, caps, &eval), "evaluate DLSS SR");
        transition(dst, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                   VK_ACCESS_SHADER_WRITE_BIT, VK_ACCESS_TRANSFER_READ_BIT);
        vkCmdCopyImageToBuffer(cmd, dst.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, staging, 1, &dst.copy);
        VkMemoryBarrier b{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        b.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        b.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                             0, 1, &b, 0, nullptr, 0, nullptr);
        submit();
        std::memcpy(output, host + dst.copy.bufferOffset, dst.bytes);
        first = false;
    }
};

void error(char* dst, u32 len, const char* message) {
    if (dst && len) std::snprintf(dst, len, "%s", message);
}
} // namespace

ASTRA_API uint32_t astra_ngx_abi() { return 0x00010000; }

ASTRA_API void* astra_ngx_open(const unsigned char* uuid, u32 width, u32 height,
                         const wchar_t* runtime, const wchar_t* cache, char* msg, u32 len) {
    try {
        if (!runtime || !cache || !width || !height || ((width | height) & 1) ||
            width > 16384 || height > 16384) throw Error("Invalid DLSS configuration");
        auto s = std::make_unique<Session>();
        s->runtime = runtime;
        s->cache = cache;
        s->w = width / 2;
        s->h = height / 2;
        s->setup(uuid);
        s->create();
        return s.release();
    } catch (const std::exception& ex) { error(msg, len, ex.what()); }
      catch (...) { error(msg, len, "Unknown NGX initialization error"); }
    return nullptr;
}

ASTRA_API int astra_ngx_eval(void* handle, const void* rgba, const void* depth, const void* motion,
                       void* out, float dx, float dy, u32 reset, char* msg, u32 len) {
    try {
        if (!handle || !rgba || !depth || !motion || !out ||
            !(std::abs(dx) <= 0.5f && std::abs(dy) <= 0.5f)) throw Error("Invalid input to DLSS");
        const void* inputs[] = {rgba, depth, motion};
        static_cast<Session*>(handle)->eval(inputs, out, dx, dy, reset != 0);
        return 1;
    } catch (const std::exception& ex) { error(msg, len, ex.what()); }
      catch (...) { error(msg, len, "Unknown NGX evaluation error"); }
    return 0;
}

ASTRA_API void astra_ngx_close(void* handle) { delete static_cast<Session*>(handle); }

// SPDX-License-Identifier: GPL-3.0-or-later
//! Only the dynamic loader is used. CPU and OpenGL can operate without Vulkan.
use super::*;
use ash::{Entry, Instance};
use std::ffi::{c_char, CStr};
pub struct Loader {
    _entry: Entry,
    pub instance: Instance,
}
impl Drop for Loader {
    fn drop(&mut self) {
        unsafe { self.instance.destroy_instance(None) }
    }
}
#[repr(C)]
pub struct Info {
    pub name: [c_char; 256],
    pub uuid: [u8; 16],
    pub vendor: u32,
    pub device: u32,
    pub driver: u32,
    pub ty: u32,
    pub api: u32,
    pub storage: u32,
}
pub struct Target {
    pub raw: vk::PhysicalDevice,
    pub family: u32,
    pub info: Info,
    pub scratch_align: u64,
    pub max_primitives: u64,
}
fn extensions() -> [&'static CStr; 3] {
    [
        ash::khr::acceleration_structure::NAME,
        ash::khr::ray_query::NAME,
        ash::khr::deferred_host_operations::NAME,
    ]
}
fn supports_rtx(vendor: u32, ty: vk::PhysicalDeviceType, name: &str) -> bool {
    vendor == 0x10de
        && ty != vk::PhysicalDeviceType::CPU
        && name.to_ascii_uppercase().contains("RTX")
}

impl Loader {
    pub unsafe fn new() -> Result<Self> {
        #[cfg(windows)]
        let entry = {
            use std::os::windows::ffi::OsStringExt;
            #[link(name = "kernel32")]
            extern "system" {
                fn GetSystemDirectoryW(buf: *mut u16, limit: u32) -> u32;
            }
            let mut path = [0u16; 1024];
            let n = GetSystemDirectoryW(path.as_mut_ptr(), path.len() as u32) as usize;
            if n == 0 || n >= path.len() {
                return Err("Cannot resolve Windows system directory".into());
            }
            let dir = std::path::PathBuf::from(std::ffi::OsString::from_wide(&path[..n]));
            Entry::load_from(dir.join("vulkan-1.dll"))
        };
        #[cfg(not(windows))]
        let entry = Entry::load();
        let entry = entry.map_err(|e| format!("Vulkan loader unavailable: {e}"))?;
        let version = entry
            .try_enumerate_instance_version()
            .at("vkEnumerateInstanceVersion")?
            .unwrap_or(0);
        if version < vk::API_VERSION_1_2 {
            return Err("Vulkan loader 1.2+ required".into());
        }
        let app = vk::ApplicationInfo::default()
            .application_name(c"Astra6.3 Ultra")
            .api_version(vk::API_VERSION_1_2);
        let create = vk::InstanceCreateInfo::default().application_info(&app);
        let instance = entry
            .create_instance(&create, None)
            .at("vkCreateInstance (is a Vulkan ICD installed?)")?;
        Ok(Self {
            _entry: entry,
            instance,
        })
    }
    pub unsafe fn choose(&self, nvidia: bool, uuid: Option<&[u8; 16]>) -> Result<Target> {
        let mut choices = Vec::new();
        let mut reasons = Vec::new();
        for raw in self
            .instance
            .enumerate_physical_devices()
            .at("vkEnumeratePhysicalDevices")?
        {
            let p = self.instance.get_physical_device_properties(raw);
            let name = CStr::from_ptr(p.device_name.as_ptr())
                .to_string_lossy()
                .into_owned();
            if nvidia && !supports_rtx(p.vendor_id, p.device_type, &name) {
                reasons.push(format!("{name}: NVIDIA RTX hardware required"));
                continue;
            }
            match self.inspect(raw, p) {
                Ok(target) => {
                    if uuid.is_none_or(|expected| *expected == target.info.uuid) {
                        let rank = match p.device_type {
                            vk::PhysicalDeviceType::DISCRETE_GPU => 4,
                            vk::PhysicalDeviceType::INTEGRATED_GPU => 3,
                            vk::PhysicalDeviceType::CPU => 0,
                            _ => 1,
                        };
                        choices.push((rank, target))
                    } else {
                        reasons.push(format!("{name}: device UUID changed"))
                    }
                }
                Err(msg) => reasons.push(format!("{name}: {msg}")),
            }
        }
        choices
            .into_iter()
            .max_by_key(|(rank, _)| *rank)
            .map(|x| x.1)
            .ok_or_else(|| {
                format!(
                    "No compatible Vulkan Ray Query device. {}",
                    reasons.join(" | ")
                )
            })
    }
    unsafe fn inspect(
        &self,
        raw: vk::PhysicalDevice,
        p: vk::PhysicalDeviceProperties,
    ) -> Result<Target> {
        let i = &self.instance;
        if p.api_version < vk::API_VERSION_1_2 {
            return Err("requires Vulkan 1.2".into());
        }
        let exts = i
            .enumerate_device_extension_properties(raw)
            .at("enumerate device extensions")?;
        for name in extensions() {
            if !exts
                .iter()
                .any(|e| CStr::from_ptr(e.extension_name.as_ptr()) == name)
            {
                return Err(format!("missing {}", name.to_string_lossy()));
            }
        }
        let mut rq = vk::PhysicalDeviceRayQueryFeaturesKHR::default();
        let mut accel = vk::PhysicalDeviceAccelerationStructureFeaturesKHR::default();
        let mut addr = vk::PhysicalDeviceBufferDeviceAddressFeatures::default();
        let mut features = vk::PhysicalDeviceFeatures2::default()
            .push_next(&mut rq)
            .push_next(&mut accel)
            .push_next(&mut addr);
        i.get_physical_device_features2(raw, &mut features);
        if rq.ray_query == 0 || accel.acceleration_structure == 0 || addr.buffer_device_address == 0
        {
            return Err(
                "rayQuery, accelerationStructure and bufferDeviceAddress features required".into(),
            );
        }
        let mut props = vk::PhysicalDeviceAccelerationStructurePropertiesKHR::default();
        let mut id = vk::PhysicalDeviceIDProperties::default();
        i.get_physical_device_properties2(
            raw,
            &mut vk::PhysicalDeviceProperties2::default()
                .push_next(&mut props)
                .push_next(&mut id),
        );
        if props.max_instance_count < 1
            || props.max_geometry_count < 1
            || props.max_descriptor_set_acceleration_structures < 1
            || props.max_per_stage_descriptor_acceleration_structures < 1
            || p.limits.max_per_stage_descriptor_storage_buffers < 7
            || p.limits.max_descriptor_set_storage_buffers < 7
            || p.limits.max_per_stage_resources < 8
            || p.limits.max_push_constants_size < 64
        {
            return Err("insufficient storage or descriptor limits".into());
        }
        let fmt = i.get_physical_device_format_properties(raw, vk::Format::R32G32B32_SFLOAT);
        if !fmt
            .buffer_features
            .contains(vk::FormatFeatureFlags::ACCELERATION_STRUCTURE_VERTEX_BUFFER_KHR)
        {
            return Err("unsupported R32G32B32 float vertices".into());
        }
        let family = i
            .get_physical_device_queue_family_properties(raw)
            .iter()
            .position(|q| q.queue_count > 0 && q.queue_flags.contains(vk::QueueFlags::COMPUTE))
            .ok_or("no compute queue")? as u32;
        Ok(Target {
            raw,
            family,
            info: Info {
                name: p.device_name,
                uuid: id.device_uuid,
                vendor: p.vendor_id,
                device: p.device_id,
                driver: p.driver_version,
                ty: p.device_type.as_raw() as u32,
                api: p.api_version,
                storage: p.limits.max_storage_buffer_range,
            },
            scratch_align: props.min_acceleration_structure_scratch_offset_alignment as u64,
            max_primitives: props.max_primitive_count,
        })
    }
    pub unsafe fn open(&self, target: &Target) -> Result<ash::Device> {
        let names = extensions().map(|s| s.as_ptr());
        let mut rq = vk::PhysicalDeviceRayQueryFeaturesKHR::default().ray_query(true);
        let mut accel = vk::PhysicalDeviceAccelerationStructureFeaturesKHR::default()
            .acceleration_structure(true);
        let mut addr =
            vk::PhysicalDeviceBufferDeviceAddressFeatures::default().buffer_device_address(true);
        let queues = [vk::DeviceQueueCreateInfo::default()
            .queue_family_index(target.family)
            .queue_priorities(&[1.])];
        let info = vk::DeviceCreateInfo::default()
            .enabled_extension_names(&names)
            .queue_create_infos(&queues)
            .push_next(&mut rq)
            .push_next(&mut accel)
            .push_next(&mut addr);
        self.instance
            .create_device(target.raw, &info, None)
            .at("vkCreateDevice")
    }
}
#[test]
fn rtx_filter() {
    assert!(!supports_rtx(
        0x10005,
        vk::PhysicalDeviceType::CPU,
        "llvmpipe"
    ));
    assert!(!supports_rtx(0x10de, vk::PhysicalDeviceType::CPU, "RTX"));
    assert!(!supports_rtx(
        0x10de,
        vk::PhysicalDeviceType::DISCRETE_GPU,
        "GeForce GTX"
    ));
    assert!(supports_rtx(
        0x10de,
        vk::PhysicalDeviceType::DISCRETE_GPU,
        "NVIDIA RTX A6000"
    ));
}

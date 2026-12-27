// SPDX-License-Identifier: GPL-3.0-or-later
//! Per-frame resource arena. All commands are issued to one compute queue.
//! A fence protects command-buffer reuse, host reads and resource teardown.
use super::{device::*, *};
use ash::{
    khr::acceleration_structure::Device as Accel,
    vk::{
        AccessFlags as Access, BufferUsageFlags as Usage, MemoryPropertyFlags as Memory,
        PipelineStageFlags as Stage,
    },
};
use std::mem::size_of_val;

#[derive(Clone, Copy)]
struct Buffer {
    handle: vk::Buffer,
    memory: vk::DeviceMemory,
    bytes: u64,
}
pub(super) struct Gpu {
    device: ash::Device,
    rt: Accel,
    queue: vk::Queue,
    target: Target,
    memory: vk::PhysicalDeviceMemoryProperties,
    pool: vk::CommandPool,
    cmd: vk::CommandBuffer,
    fence: vk::Fence,
    buffers: Vec<Buffer>,
    structures: Vec<vk::AccelerationStructureKHR>,
    set_layout: vk::DescriptorSetLayout,
    layout: vk::PipelineLayout,
    descriptor_pool: vk::DescriptorPool,
    set: vk::DescriptorSet,
    pipeline: vk::Pipeline,
    shader: vk::ShaderModule,
    _loader: Loader,
}
impl Drop for Gpu {
    fn drop(&mut self) {
        unsafe {
            let d = &self.device;
            let _ = d.device_wait_idle();
            d.destroy_command_pool(self.pool, None);
            d.destroy_fence(self.fence, None);
            d.destroy_pipeline(self.pipeline, None);
            d.destroy_shader_module(self.shader, None);
            d.destroy_descriptor_pool(self.descriptor_pool, None);
            d.destroy_pipeline_layout(self.layout, None);
            d.destroy_descriptor_set_layout(self.set_layout, None);
            for s in self.structures.drain(..).rev() {
                self.rt.destroy_acceleration_structure(s, None);
            }
            for b in self.buffers.drain(..).rev() {
                d.destroy_buffer(b.handle, None);
                d.free_memory(b.memory, None);
            }
            d.destroy_device(None);
        }
    }
}

/// All input POD types used here have initialized bytes, including the
/// 64-byte VkAccelerationStructureInstanceKHR on x86-64.
unsafe fn bytes<T>(data: &[T]) -> &[u8] {
    std::slice::from_raw_parts(data.as_ptr().cast(), size_of_val(data))
}
impl Gpu {
    pub(super) unsafe fn open(loader: Loader, target: Target) -> Result<Self> {
        let memory = loader
            .instance
            .get_physical_device_memory_properties(target.raw);
        let device = loader.open(&target)?;
        let rt = Accel::new(&loader.instance, &device);
        let queue = device.get_device_queue(target.family, 0);
        let mut g = Self {
            device,
            rt,
            queue,
            target,
            memory,
            pool: vk::CommandPool::null(),
            cmd: vk::CommandBuffer::null(),
            fence: vk::Fence::null(),
            buffers: vec![],
            structures: vec![],
            set_layout: vk::DescriptorSetLayout::null(),
            layout: vk::PipelineLayout::null(),
            descriptor_pool: vk::DescriptorPool::null(),
            set: vk::DescriptorSet::null(),
            pipeline: vk::Pipeline::null(),
            shader: vk::ShaderModule::null(),
            _loader: loader,
        };
        g.pool = g
            .device
            .create_command_pool(
                &vk::CommandPoolCreateInfo::default()
                    .queue_family_index(g.target.family)
                    .flags(vk::CommandPoolCreateFlags::RESET_COMMAND_BUFFER),
                None,
            )
            .at("command pool")?;
        g.cmd = g
            .device
            .allocate_command_buffers(
                &vk::CommandBufferAllocateInfo::default()
                    .command_pool(g.pool)
                    .command_buffer_count(1),
            )
            .at("command buffer")?[0];
        g.fence = g
            .device
            .create_fence(&vk::FenceCreateInfo::default(), None)
            .at("fence")?;
        Ok(g)
    }
    unsafe fn allocate(&mut self, bytes: u64, usage: Usage, host: bool) -> Result<Buffer> {
        if bytes == 0 {
            return Err("zero-size allocation".into());
        }
        let handle = self
            .device
            .create_buffer(
                &vk::BufferCreateInfo::default().size(bytes).usage(usage),
                None,
            )
            .at("create buffer")?;
        self.buffers.push(Buffer {
            handle,
            memory: vk::DeviceMemory::null(),
            bytes,
        });
        let req = self.device.get_buffer_memory_requirements(handle);
        let props = if host {
            Memory::HOST_COHERENT | Memory::HOST_VISIBLE
        } else {
            Memory::DEVICE_LOCAL
        };
        let ty = (0..self.memory.memory_type_count)
            .find(|&i| {
                req.memory_type_bits & (1 << i) != 0
                    && self.memory.memory_types[i as usize]
                        .property_flags
                        .contains(props)
            })
            .ok_or("no compatible Vulkan memory type")?;
        let mut ai = vk::MemoryAllocateInfo::default()
            .allocation_size(req.size)
            .memory_type_index(ty);
        let mut flags =
            vk::MemoryAllocateFlagsInfo::default().flags(vk::MemoryAllocateFlags::DEVICE_ADDRESS);
        if usage.contains(Usage::SHADER_DEVICE_ADDRESS) {
            ai = ai.push_next(&mut flags)
        }
        let mem = self
            .device
            .allocate_memory(&ai, None)
            .at("allocate memory")?;
        let b = self.buffers.last_mut().unwrap();
        b.memory = mem;
        self.device
            .bind_buffer_memory(handle, mem, 0)
            .at("bind memory")?;
        Ok(*b)
    }
    unsafe fn upload(&mut self, data: &[u8], usage: Usage) -> Result<Buffer> {
        let data = if data.is_empty() {
            &[0u8; 16][..]
        } else {
            data
        };
        let len = data.len() as u64;
        if usage.contains(Usage::STORAGE_BUFFER) && len > self.target.info.storage as u64 {
            return Err(format!(
                "Scene buffer needs {len} bytes, device limit is {}",
                self.target.info.storage
            ));
        }
        let staging = self.allocate(len, Usage::TRANSFER_SRC, true)?;
        let dst = self.allocate(len, usage | Usage::TRANSFER_DST, false)?;
        let p = self
            .device
            .map_memory(staging.memory, 0, len, vk::MemoryMapFlags::empty())
            .at("map upload")?;
        std::ptr::copy_nonoverlapping(data.as_ptr(), p.cast::<u8>(), data.len());
        self.device.unmap_memory(staging.memory);
        self.device.cmd_copy_buffer(
            self.cmd,
            staging.handle,
            dst.handle,
            &[vk::BufferCopy::default().size(len)],
        );
        Ok(dst)
    }
    unsafe fn address(&self, b: Buffer) -> u64 {
        self.device
            .get_buffer_device_address(&vk::BufferDeviceAddressInfo::default().buffer(b.handle))
    }
    unsafe fn begin(&self) -> Result<()> {
        self.device
            .begin_command_buffer(
                self.cmd,
                &vk::CommandBufferBeginInfo::default()
                    .flags(vk::CommandBufferUsageFlags::ONE_TIME_SUBMIT),
            )
            .at("begin command buffer")
    }
    unsafe fn barrier(&self, from: Stage, src: Access, to: Stage, dst: Access) {
        self.device.cmd_pipeline_barrier(
            self.cmd,
            from,
            to,
            vk::DependencyFlags::empty(),
            &[vk::MemoryBarrier::default()
                .src_access_mask(src)
                .dst_access_mask(dst)],
            &[],
            &[],
        )
    }
    unsafe fn submit(&self, progress: &mut Clock) -> Result<()> {
        self.device
            .end_command_buffer(self.cmd)
            .at("end command buffer")?;
        let command = [self.cmd];
        let submit = vk::SubmitInfo::default().command_buffers(&command);
        self.device
            .queue_submit(self.queue, &[submit], self.fence)
            .at("submit")?;
        // Drain the current batch even on cancellation. In-flight buffers must remain live.
        loop {
            match self.device.wait_for_fences(&[self.fence], true, 50_000_000) {
                Ok(()) => break,
                Err(vk::Result::TIMEOUT) => progress.poll(false),
                Err(e) => return Err(format!("Vulkan fence: {e:?}")),
            }
        }
        self.device.reset_fences(&[self.fence]).at("reset fence")?;
        progress.poll(false);
        progress.check()
    }
    unsafe fn build(
        &mut self,
        ty: vk::AccelerationStructureTypeKHR,
        geom: vk::AccelerationStructureGeometryKHR<'_>,
        n: u32,
    ) -> Result<vk::AccelerationStructureKHR> {
        let geometries = [geom];
        let mut info = vk::AccelerationStructureBuildGeometryInfoKHR::default()
            .ty(ty)
            .geometries(&geometries)
            .flags(vk::BuildAccelerationStructureFlagsKHR::PREFER_FAST_TRACE)
            .mode(vk::BuildAccelerationStructureModeKHR::BUILD);
        let mut sizes = vk::AccelerationStructureBuildSizesInfoKHR::default();
        self.rt.get_acceleration_structure_build_sizes(
            vk::AccelerationStructureBuildTypeKHR::DEVICE,
            &info,
            &[n],
            &mut sizes,
        );
        let storage = self.allocate(
            sizes.acceleration_structure_size,
            Usage::ACCELERATION_STRUCTURE_STORAGE_KHR | Usage::SHADER_DEVICE_ADDRESS,
            false,
        )?;
        let accel = self
            .rt
            .create_acceleration_structure(
                &vk::AccelerationStructureCreateInfoKHR::default()
                    .buffer(storage.handle)
                    .size(storage.bytes)
                    .ty(ty),
                None,
            )
            .at("create acceleration structure")?;
        self.structures.push(accel);
        let align = self.target.scratch_align.max(1);
        let scratch = self.allocate(
            sizes.build_scratch_size + align,
            Usage::STORAGE_BUFFER | Usage::SHADER_DEVICE_ADDRESS,
            false,
        )?;
        let address = self.address(scratch).next_multiple_of(align);
        info = info
            .dst_acceleration_structure(accel)
            .scratch_data(vk::DeviceOrHostAddressKHR {
                device_address: address,
            });
        let range = vk::AccelerationStructureBuildRangeInfoKHR::default().primitive_count(n);
        self.rt
            .cmd_build_acceleration_structures(self.cmd, &[info], &[&[range]]);
        Ok(accel)
    }
    unsafe fn geometry(
        &mut self,
        vertices: Buffer,
        count: u32,
    ) -> Result<vk::AccelerationStructureKHR> {
        let inputs =
            Usage::ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_KHR | Usage::SHADER_DEVICE_ADDRESS;
        // Eight vec3s per scene row. Reuse its first three vec3s directly as BLAS vertices.
        let indices: Vec<u32> = (0..count)
            .flat_map(|i| [8 * i, 8 * i + 1, 8 * i + 2])
            .collect();
        let index = self.upload(bytes(&indices), inputs)?;
        let triangles = vk::AccelerationStructureGeometryTrianglesDataKHR::default()
            .vertex_format(vk::Format::R32G32B32_SFLOAT)
            .vertex_data(vk::DeviceOrHostAddressConstKHR {
                device_address: self.address(vertices),
            })
            .vertex_stride(12)
            .max_vertex((count - 1) * 8 + 2)
            .index_type(vk::IndexType::UINT32)
            .index_data(vk::DeviceOrHostAddressConstKHR {
                device_address: self.address(index),
            });
        let geom = vk::AccelerationStructureGeometryKHR::default()
            .geometry_type(vk::GeometryTypeKHR::TRIANGLES)
            .flags(vk::GeometryFlagsKHR::OPAQUE)
            .geometry(vk::AccelerationStructureGeometryDataKHR { triangles });
        let build = Stage::ACCELERATION_STRUCTURE_BUILD_KHR;
        self.barrier(
            Stage::TRANSFER,
            Access::TRANSFER_WRITE,
            build | Stage::COMPUTE_SHADER,
            Access::SHADER_READ | Access::ACCELERATION_STRUCTURE_READ_KHR,
        );
        let blas = self.build(vk::AccelerationStructureTypeKHR::BOTTOM_LEVEL, geom, count)?;
        let reference = self.rt.get_acceleration_structure_device_address(
            &vk::AccelerationStructureDeviceAddressInfoKHR::default().acceleration_structure(blas),
        );
        if reference == 0 {
            return Err("null BLAS address".into());
        }
        let instance = vk::AccelerationStructureInstanceKHR {
            transform: vk::TransformMatrixKHR {
                matrix: [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.],
            },
            instance_custom_index_and_mask: vk::Packed24_8::new(0, 255),
            instance_shader_binding_table_record_offset_and_flags: vk::Packed24_8::new(0, 0),
            acceleration_structure_reference: vk::AccelerationStructureReferenceKHR {
                device_handle: reference,
            },
        };
        let instances = self.upload(bytes(&[instance]), inputs)?;
        let data = vk::AccelerationStructureGeometryInstancesDataKHR::default().data(
            vk::DeviceOrHostAddressConstKHR {
                device_address: self.address(instances),
            },
        );
        let geom = vk::AccelerationStructureGeometryKHR::default()
            .geometry_type(vk::GeometryTypeKHR::INSTANCES)
            .geometry(vk::AccelerationStructureGeometryDataKHR { instances: data });
        self.barrier(
            build | Stage::TRANSFER,
            Access::ACCELERATION_STRUCTURE_WRITE_KHR | Access::TRANSFER_WRITE,
            build,
            Access::ACCELERATION_STRUCTURE_READ_KHR | Access::SHADER_READ,
        );
        let tlas = self.build(vk::AccelerationStructureTypeKHR::TOP_LEVEL, geom, 1)?;
        self.barrier(
            build,
            Access::ACCELERATION_STRUCTURE_WRITE_KHR,
            Stage::COMPUTE_SHADER,
            Access::ACCELERATION_STRUCTURE_READ_KHR,
        );
        Ok(tlas)
    }
    unsafe fn configure(
        &mut self,
        tlas: vk::AccelerationStructureKHR,
        buffers: [Buffer; 7],
    ) -> Result<()> {
        let d = &self.device;
        let acc = vk::DescriptorType::ACCELERATION_STRUCTURE_KHR;
        let storage = vk::DescriptorType::STORAGE_BUFFER;
        let stage = vk::ShaderStageFlags::COMPUTE;
        let bindings = (0..8)
            .map(|i| {
                vk::DescriptorSetLayoutBinding::default()
                    .binding(i)
                    .descriptor_type(if i == 0 { acc } else { storage })
                    .descriptor_count(1)
                    .stage_flags(stage)
            })
            .collect::<Vec<_>>();
        self.set_layout = d
            .create_descriptor_set_layout(
                &vk::DescriptorSetLayoutCreateInfo::default().bindings(&bindings),
                None,
            )
            .at("descriptor layout")?;
        let push = vk::PushConstantRange::default().stage_flags(stage).size(64);
        let layouts = [self.set_layout];
        self.layout = d
            .create_pipeline_layout(
                &vk::PipelineLayoutCreateInfo::default()
                    .set_layouts(&layouts)
                    .push_constant_ranges(&[push]),
                None,
            )
            .at("pipeline layout")?;
        let sizes = [
            vk::DescriptorPoolSize {
                ty: acc,
                descriptor_count: 1,
            },
            vk::DescriptorPoolSize {
                ty: storage,
                descriptor_count: 7,
            },
        ];
        self.descriptor_pool = d
            .create_descriptor_pool(
                &vk::DescriptorPoolCreateInfo::default()
                    .pool_sizes(&sizes)
                    .max_sets(1),
                None,
            )
            .at("descriptor pool")?;
        self.set = d
            .allocate_descriptor_sets(
                &vk::DescriptorSetAllocateInfo::default()
                    .descriptor_pool(self.descriptor_pool)
                    .set_layouts(&layouts),
            )
            .at("descriptor set")?[0];
        let handles = [tlas];
        let mut as_info = vk::WriteDescriptorSetAccelerationStructureKHR::default()
            .acceleration_structures(&handles);
        let info = buffers.map(|b| {
            vk::DescriptorBufferInfo::default()
                .buffer(b.handle)
                .range(b.bytes)
        });
        let mut writes = vec![vk::WriteDescriptorSet::default()
            .dst_set(self.set)
            .dst_binding(0)
            .descriptor_type(acc)
            .descriptor_count(1)
            .push_next(&mut as_info)];
        for (i, b) in info.iter().enumerate() {
            writes.push(
                vk::WriteDescriptorSet::default()
                    .dst_set(self.set)
                    .dst_binding(i as u32 + 1)
                    .descriptor_type(storage)
                    .buffer_info(std::slice::from_ref(b)),
            );
        }
        d.update_descriptor_sets(&writes, &[]);
        let spv = include_bytes!("../../shaders/ray.spv");
        let code = ash::util::read_spv(&mut std::io::Cursor::new(spv))
            .map_err(|e| format!("SPIR-V: {e}"))?;
        self.shader = d
            .create_shader_module(&vk::ShaderModuleCreateInfo::default().code(&code), None)
            .at("ray query shader")?;
        let compute = vk::PipelineShaderStageCreateInfo::default()
            .module(self.shader)
            .stage(stage)
            .name(c"main");
        let pipe = vk::ComputePipelineCreateInfo::default()
            .stage(compute)
            .layout(self.layout);
        self.pipeline = match d.create_compute_pipelines(vk::PipelineCache::null(), &[pipe], None) {
            Ok(v) => v[0],
            Err((v, e)) => {
                for p in v {
                    d.destroy_pipeline(p, None)
                }
                return Err(format!("compute pipeline: {e:?}"));
            }
        };
        Ok(())
    }

    pub(super) unsafe fn render(&mut self, job: Job<'_>, progress: &mut Clock) -> Result<()> {
        let [w, h, spp, bounces, seed, nt, lights, mode] = job.frame;
        if nt.max(1) as u64 > self.target.max_primitives {
            return Err("BLAS primitive limit exceeded".into());
        }
        let side: u32 = if self.target.info.ty == vk::PhysicalDeviceType::CPU.as_raw() as u32 {
            64
        } else {
            128
        };
        let tile_bytes = u64::from(side * side) * 32;
        let staging = self.allocate(tile_bytes, Usage::TRANSFER_DST, true)?;
        let pixels = self.allocate(
            tile_bytes,
            Usage::STORAGE_BUFFER | Usage::TRANSFER_SRC,
            false,
        )?;
        self.begin()?;
        // A degenerate BLAS keeps the descriptor valid even in an empty scene.
        let raw = if nt == 0 { &[[0.0; 24]][..] } else { job.tri };
        let vertices = self.upload(
            bytes(raw),
            Usage::STORAGE_BUFFER
                | Usage::SHADER_DEVICE_ADDRESS
                | Usage::ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_KHR,
        )?;
        let mats = self.upload(bytes(job.mat), Usage::STORAGE_BUFFER)?;
        let lamps = self.upload(bytes(job.light), Usage::STORAGE_BUFFER)?;
        let uv = self.upload(bytes(job.uv), Usage::STORAGE_BUFFER)?;
        let tex = self.upload(bytes(job.tex), Usage::STORAGE_BUFFER)?;
        let frame = self.upload(bytes(job.history), Usage::STORAGE_BUFFER)?;
        let tlas = self.geometry(vertices, nt.max(1))?;
        self.submit(progress)?;
        self.configure(tlas, [vertices, mats, lamps, uv, tex, frame, pixels])?;
        let chunk = (64 / (1 + bounces))
            .clamp(1, 16)
            .min((32 / lights.max(1)).max(1));
        let compute = Stage::COMPUTE_SHADER;
        let d = &self.device;
        for y in (0..h).step_by(side as usize) {
            let th = (h - y).min(side);
            for x in (0..w).step_by(side as usize) {
                let tw = (w - x).min(side);
                let len = (tw * th * 32) as u64;
                let mut offset = 0;
                while offset < spp {
                    let batch = chunk.min(spp - offset);
                    let push = [
                        x,
                        y,
                        tw,
                        th,
                        offset,
                        batch,
                        bounces,
                        seed,
                        w,
                        h,
                        lights,
                        nt,
                        job.jitter[0].to_bits(),
                        job.jitter[1].to_bits(),
                        (mode as f32).to_bits(),
                        0,
                    ];
                    self.begin()?;
                    self.barrier(
                        compute | Stage::TRANSFER,
                        Access::SHADER_WRITE | Access::TRANSFER_READ,
                        compute,
                        Access::SHADER_READ | Access::SHADER_WRITE,
                    );
                    d.cmd_bind_pipeline(self.cmd, vk::PipelineBindPoint::COMPUTE, self.pipeline);
                    d.cmd_bind_descriptor_sets(
                        self.cmd,
                        vk::PipelineBindPoint::COMPUTE,
                        self.layout,
                        0,
                        &[self.set],
                        &[],
                    );
                    d.cmd_push_constants(
                        self.cmd,
                        self.layout,
                        vk::ShaderStageFlags::COMPUTE,
                        0,
                        bytes(&push),
                    );
                    d.cmd_dispatch(self.cmd, tw.div_ceil(8), th.div_ceil(8), 1);
                    offset += batch;
                    if offset == spp {
                        self.barrier(
                            compute,
                            Access::SHADER_WRITE,
                            Stage::TRANSFER,
                            Access::TRANSFER_READ,
                        );
                        d.cmd_copy_buffer(
                            self.cmd,
                            pixels.handle,
                            staging.handle,
                            &[vk::BufferCopy::default().size(len)],
                        );
                        self.barrier(
                            Stage::TRANSFER,
                            Access::TRANSFER_WRITE,
                            Stage::HOST,
                            Access::HOST_READ,
                        );
                    }
                    self.submit(progress)?;
                    progress.done += u64::from(tw * th * batch);
                }
                let p = d
                    .map_memory(staging.memory, 0, len, vk::MemoryMapFlags::empty())
                    .at("map result")?;
                let samples = std::slice::from_raw_parts(p.cast::<[f32; 8]>(), (tw * th) as usize);
                let scale = 1. / spp as f32;
                for (dy, row) in samples.chunks_exact(tw as usize).enumerate() {
                    let idx = (y as usize + dy) * w as usize + x as usize;
                    for (dst, src) in job.output[idx..idx + row.len()].iter_mut().zip(row) {
                        *dst = *src;
                        for channel in &mut dst[..4] {
                            *channel *= scale
                        }
                    }
                }
                d.unmap_memory(staging.memory);
            }
        }
        progress.poll(true);
        progress.check()
    }
}

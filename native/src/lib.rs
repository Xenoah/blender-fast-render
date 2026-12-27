// SPDX-License-Identifier: GPL-3.0-or-later
mod bvh;
mod math;
#[no_mangle]
pub extern "C" fn astra_version() -> u32 {
    0x060300
}
/// # Safety
/// `tri` must address n rows, `nodes` must have space for 2*n rows and
/// `order` for n indices. All arrays must be aligned, live and disjoint.
#[no_mangle]
pub unsafe extern "C" fn astra_bvh(
    tri: *const [f32; 24],
    n: usize,
    nodes: *mut bvh::Node,
    order: *mut u32,
) -> usize {
    if n == 0 || n > 100_000_000 || tri.is_null() || nodes.is_null() || order.is_null() {
        return 0;
    }
    std::panic::catch_unwind(|| {
        let (tree, indices) = bvh::build(std::slice::from_raw_parts(tri, n));
        std::ptr::copy_nonoverlapping(tree.as_ptr(), nodes, tree.len());
        std::ptr::copy_nonoverlapping(indices.as_ptr(), order, n);
        tree.len()
    })
    .unwrap_or(0)
}

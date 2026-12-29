#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run from repository root with blender_fast_render installed and Pelagos.blend in OUTPUT.
set -eu
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 LP_NUM_THREADS=4
OUT="${1:?Path to output directory containing Pelagos.blend}"
job() {
    echo "START $2" "$(date -u)"
    python3 tests/heavy_monitor.py "$OUT/logs/$2" -- blender -b "$OUT/Pelagos.blend" -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/heavy_render.py -- "$OUT/$1" "${@:2}"
    grep '^MEASURE ' "$OUT/logs/$2.log"
}
case "${2:-all}" in
    all|compare)
        job frames cpu CPU 640 16 --repeat 3
        job frames cycles CYCLES 640 16 --repeat 3
        job frames ref CYCLES 640 128 --seed 1042
        ;;
esac
case "${2:-all}" in
    all|full)
        job full fhd_astra CPU 1920 32
        job full fhd_cycles CYCLES 1920 32
        ;;
esac
case "${2:-all}" in
    all|mesa)
        job frames gl GL 640 4
        job frames vk VULKAN 640 4
        ;;
esac
case "${2:-all}" in
    all|regions)
        python3 tests/heavy_monitor.py "$OUT/logs/regions" -- blender -b "$OUT/Pelagos.blend" -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/heavy_regions.py -- "$OUT"
        ;;
esac
case "${2:-all}" in
    all|uhd)
        job full uhd_astra CPU 3840 8
        ;;
esac

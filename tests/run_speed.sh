#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run with two already-installed ZIPs on Linux. See docs/SPEED.md.
set -eu
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 LP_NUM_THREADS=4
output_dir="${1:?Path to a new results directory containing Pelagos.blend}"
prior_profile="${2:?Path to 6.3.1 profile with scripts and config}"
current_profile="${3:?Path to 6.3.2 profile with scripts and config}"
test -f "$output_dir/Pelagos.blend"
test ! -e "$output_dir/summary.json"
test ! -e "$output_dir/logs"
mkdir -p "$output_dir/logs" "$output_dir/reverse/logs" "$output_dir/studio"
cp "$output_dir/Pelagos.blend" "$output_dir/reverse/"
measure_cpu_render() {
    local folder="$1" mode="$2" group="$3" profile="$current_profile" width=640 maximum=16 repeats=3
    if [ "$mode" = prior ]; then profile="$prior_profile"; fi
    if [ "$group" = full ]; then width=1920; maximum=32; repeats=0; fi
    BLENDER_USER_SCRIPTS="$profile/scripts" BLENDER_USER_CONFIG="$profile/config" \
      python3 tests/heavy_monitor.py "$folder/logs/${mode}_${group}" -- \
      blender -b "$folder/Pelagos.blend" -t 4 --addons astra_ultra --python-exit-code 1 \
      -P tests/speed_bench.py -- "$folder/$group" "$mode" "$width" "$maximum" "$repeats"
}
for mode in prior guided fixed balanced; do measure_cpu_render "$output_dir" "$mode" full; done
for mode in prior fixed guided; do measure_cpu_render "$output_dir" "$mode" frames; done
for mode in guided fixed prior; do measure_cpu_render "$output_dir/reverse" "$mode" frames; done
export BLENDER_USER_SCRIPTS="$current_profile/scripts" BLENDER_USER_CONFIG="$current_profile/config"
for setting in FIXED GUIDED; do
    blender -b --factory-startup -t 4 --addons astra_ultra --python-exit-code 1 \
      --python-expr "import bpy; bpy.context.scene.astra.sampling='$setting'" \
      -P tests/bench.py -- --mode astra --out "$output_dir/studio/$setting" --samples 16
done
blender -b --factory-startup -t 4 --addons astra_ultra --python-exit-code 1 \
  -P tests/bench.py -- --mode reference --out "$output_dir/studio" --ref-samples 128
blender -b "$output_dir/Pelagos.blend" -t 4 --addons astra_ultra --python-exit-code 1 \
  -P tests/heavy_render.py -- "$output_dir/frames" ref CYCLES 640 128 --seed 1042
blender -b "$output_dir/Pelagos.blend" -t 4 --addons astra_ultra --python-exit-code 1 \
  -P tests/heavy_regions.py -- "$output_dir"
python3 tests/heavy_quality.py "$output_dir/frames" --strict-repeats
python3 tests/compare_speed.py "$output_dir"

#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run from source root in Linux, with old and new ZIPs in separate profiles.
set -eu
dir="${1:?New results directory containing Pelagos.blend}"
old="${2:?6.3.2 profile path}"
new="${3:?6.3.4 profile path}"
test -f "$dir/Pelagos.blend"
test ! -e "$dir/logs"
mkdir -p "$dir/logs" "$dir/tests" "$dir/proof"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 LP_NUM_THREADS=4
use_profile_for_test() {
    export BLENDER_USER_SCRIPTS="$1/scripts" BLENDER_USER_CONFIG="$1/config"
}
measure_fixed_render() {
    local group=$1 mode=$2 addon=blender_fast_render name="${1}_${2}" w=1920 n=32
    if [ "$mode" = prior ]; then use_profile_for_test "$old"; addon=astra_ultra; else use_profile_for_test "$new"; fi
    if [ "$group" = small ]; then w=640; n=16; fi
    if [ "$group" = detail ] || [ "$group" = pearl ]; then name="$group"; fi
    python3 tests/heavy_monitor.py "$dir/logs/$name" -- \
        blender -b "$dir/Pelagos.blend" -t 4 --addons "$addon" --python-exit-code 1 \
        -P tests/exact_bench.py -- "$dir/$group" "$mode" "$w" "$n"
}
use_profile_for_test "$old"
blender -b --factory-startup -t 4 --addons astra_ultra --python-exit-code 1 \
    -P tests/test_color.py -- "$dir/proof/old" --baseline > "$dir/tests/oldcolor.log" 2>&1
use_profile_for_test "$new"
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 \
    -P tests/test_color.py -- "$dir/proof/new" --gpu > "$dir/tests/color.log" 2>&1
measure_fixed_render full prior
measure_fixed_render small prior
measure_fixed_render small new
measure_fixed_render full new
measure_fixed_render detail detail
measure_fixed_render pearl pearl
python3 tests/check_exact.py "$dir"

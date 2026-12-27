# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare full-frame float32 RGB EXRs in one benchmark directory with ref.exr.

Use one resolution and one scene per directory. Prefixes must encode every
setting that differs, including the seed and sample count. A trailing _cold
or _<number> denotes a repeat. Delta is measured from the first sorted file
of the group. Pass --strict-repeats to fail on any nonzero repeat delta.
"""
import argparse
import json
from pathlib import Path
import re

import numpy as np
import OpenEXR
from scipy.ndimage import median_filter

from analyze import compare, load_exr


def frame_size(path):
    with OpenEXR.File(str(path), header_only=True) as exr:
        header = exr.header()
        channels = header['channels']
        if (len(exr.parts) != 1 or sorted(c.name for c in channels) != ['B', 'G', 'R']
                or any(c.xSampling != 1 or c.ySampling != 1 for c in channels)):
            raise ValueError(f'{path.name} requires one full-resolution RGB layer')
        lo, hi = header['dataWindow']
        if np.any(lo) or not np.array_equal(header['dataWindow'], header['displayWindow']):
            raise ValueError(f'{path.name} must be a full frame starting at (0, 0)')
        size = tuple(int(x)+1 for x in hi)
        if min(size) < 11:
            raise ValueError(f'{path.name} is too small for the 11x11 SSIM window')
        return size


def inspect(rgb, name):
    y = rgb @ np.array([.2126, .7152, .0722])
    if np.ptp(y) == 0:
        raise ValueError(f'{name} is blank')
    if y.max(axis=0).min() <= 0 or y.max(axis=1).min() <= 0:
        raise ValueError(f'{name} contains an empty scanline or column')
    # Same bright-outlier heuristic as motion.py. Real highlights count too.
    center = y[1:-1, 1:-1]
    local = median_filter(y, size=3)[1:-1, 1:-1]
    spikes = np.count_nonzero((center > 1.) & (center > 5.*local))
    return dict(width=y.shape[1], height=y.shape[0], peak=float(rgb.max()),
                mean_y=float(y.mean()), spikes=int(spikes))


def measure(folder):
    ref = folder/'ref.exr'
    if not ref.is_file():
        raise FileNotFoundError(f'Required reference missing: {ref}')
    size = frame_size(ref)
    target = load_exr(ref, size)
    groups = {}
    for path in sorted(folder.glob('*.exr')):
        if frame_size(path) != size:
            raise ValueError(f'{path.name} does not match reference size {size}')
        key = re.sub(r'_(?:cold|[0-9]+)$', '', path.stem)
        groups.setdefault(key, []).append(path)
    if sum(map(len, groups.values())) < 2:
        raise ValueError('Expected at least one trial alongside ref.exr')
    rows = {}
    for paths in groups.values():
        first = None
        for path in paths:
            rgb = target if path == ref else load_exr(path, size)
            row = inspect(rgb, path.name)
            quality = compare(rgb, target)
            row.update(rgb_rmse=quality['rgb_rmse'], y_ssim=quality['y_ssim'])
            if first is None:
                first = rgb
            row['max_repeat_delta'] = float(np.max(np.abs(rgb-first)))
            row['changed_channels'] = int(np.count_nonzero(rgb != first))
            rows[path.stem] = row
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--strict-repeats', action='store_true')
    args = parser.parse_args()
    rows = measure(args.folder)
    output = args.folder/'quality.json'
    output.write_text(json.dumps(rows, indent=2, sort_keys=True, allow_nan=False)+'\n',
                      encoding='utf8')
    changed = [k for k, row in rows.items() if row['changed_channels']]
    print(f'{output}: {len(rows)} EXRs checked, {len(changed)} differ from their first repeat')
    if args.strict_repeats and changed:
        raise SystemExit('Non-identical repeats: ' + ', '.join(changed))

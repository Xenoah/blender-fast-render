# SPDX-License-Identifier: GPL-3.0-or-later
"""Evaluate linear 32-bit RGB captures. Run: python tests/compare_hitsuji.py OUT/proof."""
from pathlib import Path
import sys
import json

import numpy as np
from analyze import compare, load_exr


def run(path):
    size = (960, 720)
    def image(mode):
        return load_exr(path/(mode+'.exr'), size)
    ref = image('reference')
    rows = {}
    for mode in ('old', 'new', 'cycles'):
        meta = json.loads((path/(mode+'.json')).read_text())
        assert meta['frame'] == 174 and meta['spp'] == 16 and meta['bounces'] == 3
        rgb = image(mode)
        quality = compare(rgb, ref)
        quality.update(rgb_mae=float(np.mean(np.abs(rgb-ref))))
        rows[mode] = dict(meta, **quality)
    assert rows['new']['rgb_mae'] < .03 and rows['new']['rgb_rmse'] < .04
    assert rows['new']['y_ssim'] > .85
    reduction = {}
    for label, key in (('cold', 'seconds'), ('warm', 'warm_full_median')):
        reduction[label] = (1.-rows['new'][key]/rows['cycles'][key])*100.
    data = dict(reference='Cycles CPU 64 spp', reduction_pct_vs_cycles=reduction, rows=rows)
    (path/'comparison.json').write_text(json.dumps(data, indent=2)+'\n')
    print(json.dumps(data, indent=2))


if __name__ == '__main__':
    run(Path(sys.argv[1]))

# SPDX-License-Identifier: GPL-3.0-or-later
"""Recheck the CPU and GL outputs of bench.py against an earlier benchmark."""
import argparse
import json
from pathlib import Path
import statistics

import numpy as np

import analyze


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def run(reference, current, tolerance):
    base = read(reference/'timings.json')
    ref, = [r for r in base['records'] if r['phase']=='reference']
    size = ref['width'], ref['height']
    target = analyze.load_exr(reference/'reference.exr',size)
    if ref['backend']!='CYCLES' or ref['seed']==base['seed']:
        raise ValueError('Expected an independent Cycles reference')
    report = {
        'size':size, 'reference_spp':ref['samples'], 'max_abs_tolerance':tolerance,
        'timing_note':'Fresh single calls. Times are observations, not comparable warm medians.',
        'pass':True
    }
    for stem, backend in [('astra','CPU'),('gl','GL')]:
        prior = base if backend=='CPU' else read(reference/'gl.json')
        fresh = read(current/f'{stem}.json')
        for key in ('blender','threads','max_bounces','filter','denoise','adaptive','seed','transform','look'):
            if fresh[key]!=prior[key] or base[key]!=prior[key]:
                raise ValueError(f'Mismatched parameter {key} for {backend}')
        rows = [r for r in prior['records'] if r['backend']==backend and r['phase'] in ('warm','single')]
        row, = fresh['records']
        if row['phase']!='single' or row['backend']!=backend or not rows:
            raise ValueError(f'Expected --mode {stem} output')
        for r in [row,*rows]:
            if ((r['width'],r['height']) != size or r['samples']!=rows[0]['samples']
                or r['samples']>=ref['samples'] or r['seed']!=base['seed'] or r['seconds']<=0):
                raise ValueError(f'Invalid or mismatched frame for {backend}')
        old = analyze.load_exr(reference/f'{stem}.exr',size)
        new = analyze.load_exr(current/f'{stem}.exr',size)
        analyze.load_png(current/f'{stem}.png',size)
        diff = abs(old-new)
        passed = bool(diff.max()<=tolerance)
        report[backend] = {
            'samples':row['samples'], 'pass':passed, 'max_abs_delta':float(diff.max()),
            'changed_channel_count':int(np.count_nonzero(diff)),
            'before_vs_after':analyze.compare(old,new),
            'before_vs_reference':analyze.compare(old,target),
            'after_vs_reference':analyze.compare(new,target),
            'old_phase':rows[0]['phase'], 'old_median_seconds':statistics.median(r['seconds'] for r in rows),
            'old_cold_seconds':next((r['seconds'] for r in prior['records']
                                      if r['backend']==backend and r['phase']=='cold'),None),
            'fresh_single_seconds':row['seconds']
        }
        report['pass'] &= passed
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',required=True,type=Path)
    parser.add_argument('--current',required=True,type=Path)
    parser.add_argument('--atol',type=float,default=0.0)
    args = parser.parse_args()
    if not 0 <= args.atol < float('inf') or args.current.resolve()==args.reference.resolve():
        parser.error('Use distinct directories and a finite nonnegative tolerance')
    metrics = run(args.reference,args.current,args.atol)
    text = json.dumps(metrics,indent=2)
    (args.current/'regression.json').write_text(text+'\n',encoding='utf8')
    print(text)
    if not metrics['pass']:
        raise SystemExit(1)

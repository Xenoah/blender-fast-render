# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux: python3 tests/heavy_monitor.py /path/run -- blender -b ...

wall_seconds spans process launch through exit, including startup and file I/O.
peak_rss_mib is Linux wait4's maximum RSS for an individual process, not the
sum of a process tree. The separately sampled tree RSS double-counts shared
pages and may miss short-lived processes. Neither metric measures GPU memory.
"""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


INTERVAL = 0.25


def sample(pid):
    """Find descendants using PPid. Some kernels omit /proc/*/task/*/children."""
    children = {}
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            # The comm field can contain spaces and closing parentheses.
            fields = Path('/proc', name, 'stat').read_bytes().rsplit(b')', 1)[1].split()
            children.setdefault(int(fields[1]), []).append(int(name))
        except (OSError, IndexError, ValueError):
            continue
    queue, seen = [pid], set()
    rss = hwm = None
    total = count = 0
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        queue.extend(children.get(current, ()))
        try:
            lines = Path('/proc', str(current), 'status').read_bytes().splitlines()
            mem = {line.split()[0]: int(line.split()[1]) / 1024 for line in lines
                   if line.startswith((b'VmRSS:', b'VmHWM:'))}
            size = mem[b'VmRSS:']
        except (OSError, IndexError, KeyError, ValueError):
            continue
        if current == pid:
            rss, hwm = size, mem.get(b'VmHWM:')
        total += size
        count += 1
    return rss, hwm, total, count


def monitor(prefix, command):
    Path(prefix).parent.mkdir(parents=True, exist_ok=True)
    stats = dict(sample_count=0, sample_interval_seconds=INTERVAL,
                 peak_sampled_rss_mib=None, peak_sampled_vmhwm_mib=None,
                 peak_sampled_tree_rss_mib=None, peak_sampled_processes=0)
    done = threading.Event()
    with open(prefix + '.log', 'wb', buffering=0) as log, \
            open(prefix + '.csv', 'w', newline='', buffering=1) as trace:
        writer = csv.writer(trace)
        writer.writerow(('seconds', 'rss_mib', 'vmhwm_mib', 'tree_rss_mib', 'processes'))

        def record():
            try:
                while not done.is_set():
                    values = sample(proc.pid)
                    if values[0] is not None:
                        writer.writerow((round(time.perf_counter()-start, 6), *values))
                        stats['sample_count'] += 1
                        for key, value in zip(('rss_mib', 'vmhwm_mib', 'tree_rss_mib', 'processes'), values):
                            field = 'peak_sampled_' + key
                            if value is not None:
                                stats[field] = max(value, stats[field] or 0)
                    done.wait(INTERVAL)
            except OSError as exc:
                stats['sampling_error'] = str(exc)

        start = time.perf_counter()
        try:
            proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                    bufsize=0, env={**os.environ, 'PYTHONUNBUFFERED':'1'})
        except OSError as exc:
            log.write((str(exc) + '\n').encode())
            stats.update(exit_code=127, launch_error=str(exc), peak_rss_mib=None,
                         wall_seconds=time.perf_counter()-start, cpu_seconds=None)
        else:
            sampler = threading.Thread(target=record, daemon=True)
            sampler.start()
            try:
                _, status, usage = os.wait4(proc.pid, 0)
                elapsed = time.perf_counter() - start
                proc.returncode = os.waitstatus_to_exitcode(status)
            finally:
                done.set()
                if proc.returncode is None:
                    proc.kill()
                    proc.wait()
                sampler.join()
            stats.update(exit_code=proc.returncode, wall_seconds=elapsed,
                         peak_rss_mib=usage.ru_maxrss / 1024,
                         cpu_seconds=usage.ru_utime + usage.ru_stime,
                         user_seconds=usage.ru_utime, system_seconds=usage.ru_stime,
                         major_page_faults=usage.ru_majflt)
    Path(prefix + '.json').write_text(json.dumps(stats, indent=2) + '\n', encoding='utf8')
    return stats['exit_code'] if stats['exit_code'] >= 0 else 128 - stats['exit_code']


if __name__ == '__main__':
    if len(sys.argv) < 4 or sys.argv[2] != '--' or not sys.platform.startswith('linux'):
        raise SystemExit('Linux usage: python3 tests/heavy_monitor.py /path/run -- COMMAND [ARGS...]')
    raise SystemExit(monitor(sys.argv[1], sys.argv[3:]))

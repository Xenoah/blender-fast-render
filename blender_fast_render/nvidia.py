# SPDX-License-Identifier: GPL-3.0-or-later
"""Compatibility entry points for scripts using the original device checks."""
from . import vulkan, dlss


def probe():
    return vulkan.probe(nvidia=True)


def dlss_probe():
    try:
        return dlss.probe(vulkan.info(nvidia=True)['uuid'])
    except (RuntimeError, OSError) as exc:
        return False, 'DLSS requires NVIDIA RTX: ' + str(exc)

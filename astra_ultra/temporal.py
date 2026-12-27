# SPDX-License-Identifier: GPL-3.0-or-later
"""One committed DLSS camera/geometry snapshot per process, no Blender references.

Only one sequential render stream can accumulate history. Cuts use timeline
markers plus camera-motion thresholds. A procedural remesh that quietly reuses
all source IDs and indices can evade topology detection. No material/lighting
motion, transparency or disocclusion masks are modeled here.
"""
import atexit
from threading import Lock

import numpy as np


_lock = Lock()
_history = None
_generation = 0


def clear():
    """Invalidate the previous snapshot and any still pending commit."""
    global _history, _generation
    with _lock:
        _history = None
        _generation += 1


def _radical_inverse(index, base):
    value, scale = 0., 1.
    while index:
        index, digit = divmod(index, base)
        scale /= base
        value += digit*scale
    return value


def _identity(obj):
    original = getattr(obj, 'original', obj)
    uid = getattr(original, 'session_uid', None)
    if uid is None and hasattr(original, 'as_pointer'):
        uid = original.as_pointer()
    return (getattr(original, 'name_full', getattr(original, 'name', '')), uid)


def _cut(cam, previous, positions):
    # Camera basis: lower-left ray, horizontal and vertical deltas, forward.
    if not np.array_equal(cam[[3,7,11]],previous[[3,7,11]]):
        return True
    for start in (8,12,20):
        a,b = cam[start:start+3],previous[start:start+3]
        na,nb = float(np.linalg.norm(a)),float(np.linalg.norm(b))
        if not np.isclose(na,nb,rtol=1e-4,atol=1e-9):
            return True
        if na*nb and np.dot(a,b) < .70710678*na*nb:
            return True
        if start!=20 and na*nb:
            # Camera shifts change the corner offset along the rotated basis.
            pa = np.dot(a,cam[4:7])/na
            pb = np.dot(b,previous[4:7])/nb
            if not np.isclose(pa,pb,rtol=1e-4,atol=1e-6):
                return True
    shift = np.linalg.norm(cam[:3]-previous[:3])
    if shift:
        # Estimate the visible depth scale without scanning the entire mesh.
        vertices = positions.reshape(-1,3)
        sample = vertices[::max(1,len(vertices)//1024)]
        depths = (sample-previous[:3]) @ previous[20:23]
        positive = depths[depths>0]
        scale = float(np.median(positive)) if positive.size else 1.
        if shift > max(scale*.5,1.e-4):
            return True
    return False


def prepare(scene, data):
    """Return flat history, top-left pixel jitter, 1=reset or 2=history, commit().

    Call commit only after successful NGX evaluation. Repeated/skipped frames,
    changes of render stream, every new timeline marker and projection or large
    view changes reset history. Missing topology metadata always forces reset.
    """
    global _generation
    cam = np.array(data['cam'],dtype=np.float32,copy=True).reshape(24)
    triangles = np.asarray(data['tri'])
    if triangles.ndim!=2 or triangles.shape[1]<9 or not np.isfinite(cam).all():
        raise ValueError('Invalid DLSS camera or triangle data')
    xyz = np.array(triangles[:,:9],dtype=np.float32,order='C',copy=True).reshape(-1)
    if not np.isfinite(xyz).all():
        raise ValueError('Invalid triangle coordinates')
    frame = int(scene.frame_current)
    markers = getattr(scene,'timeline_markers',())
    shot = max(((m.frame,m.name) for m in markers if m.frame<=frame),default=None)
    camera = getattr(scene,'camera',None)
    topology = data.get('topology')
    key = (_identity(scene),_identity(camera),_identity(getattr(camera,'data',None)),
           data.get('view_layer'),shot,getattr(scene,'frame_subframe',0.),
           int(data['w']),int(data['h']),len(xyz),topology)
    with _lock:
        _generation += 1
        ticket = _generation
        prev = _history
    valid = (prev is not None and topology is not None and prev[0]==key
             and frame==prev[1]+1 and not _cut(cam,prev[2],prev[3]))
    index = (prev[4]%32)+1 if valid else 1
    jitter = (_radical_inverse(index,2)-.5,_radical_inverse(index,3)-.5)
    packed = np.concatenate((cam,prev[2],prev[3])) if valid else np.concatenate((cam,cam))
    snapshot = (key,frame,cam,xyz,index)

    def commit():
        global _history, _generation
        with _lock:
            if ticket != _generation:
                return False
            _history = snapshot
            _generation += 1
            return True

    return packed,jitter,2 if valid else 1,commit


atexit.register(clear)

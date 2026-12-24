# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""The C exports of hdCycles.dll for hosts, called with ctypes: the only module that does.

mayaHydra loads the DLL at its first draw. Until then most functions find no delegate; the AOVs
and bake UVs must be there before the first draw that renders, so those load it from this module's
hydra folder. What a context manager sets in the delegate, it clears at the end.

The final_aovs() and motion() context managers are None when this hdCycles.dll cannot do it, for
the caller to go on without.
"""

import ctypes
import mmap
import os
from contextlib import contextmanager
from functools import lru_cache
from types import SimpleNamespace

import maya.api.OpenMaya as om

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'hydra', 'hdCycles.dll')
_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_float)
_INT = ctypes.POINTER(ctypes.c_int)
# Of the exports: (result, arguments).
_TYPES = {
    'HdCyclesSetRenderCallback': (None, [_CALLBACK]),
    'HdCyclesRenderProgress': (ctypes.c_int, [_INT, _INT, ctypes.POINTER(ctypes.c_float)]),
    'HdCyclesStopRender': (ctypes.c_int, []),
    'HdCyclesRenderPixels': (ctypes.c_int, [ctypes.c_void_p, _INT, _INT]),
    'HdCyclesWriteImage': (ctypes.c_int, [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int,
                                          ctypes.c_int]),
    'HdCyclesSetFinalAovs': (None, [ctypes.c_char_p]),
    'HdCyclesWriteFinalAovs': (ctypes.c_int, [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p]),
    'HdCyclesSetBakeUVs': (None, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_int]),
    'HdCyclesMotionBegin': (None, []),
    'HdCyclesMotionCapture': (ctypes.c_int, [ctypes.c_float, ctypes.c_int]),
    'HdCyclesMotionEnd': (ctypes.c_int, [ctypes.c_int]),
    'HdCyclesSetPrimOverrides': (ctypes.c_int, [ctypes.c_char_p]),
}


def _dll(load=False):
    """hdCycles.dll once mayaHydra has loaded it, else None. load: load it from this module."""
    kernel32 = ctypes.windll.kernel32
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    handle = kernel32.GetModuleHandleW('hdCycles.dll')
    if handle:
        dll = ctypes.CDLL('hdCycles.dll', handle=handle)
    elif load:
        try:
            dll = ctypes.CDLL(_PATH)
        except OSError:
            return None
    else:
        return None
    for name, (result, arguments) in _TYPES.items():
        if hasattr(dll, name):  # Older ones miss some.
            getattr(dll, name).restype = result
            getattr(dll, name).argtypes = arguments
    return dll


def _final_dll():
    """The loaded DLL for final frames, else None."""
    dll = _dll()
    if dll and not hasattr(dll, 'HdCyclesSetRenderCallback'):
        raise RuntimeError('Cycles: this hdCycles.dll cannot render final frames, update maCycles')
    return dll


def loaded():
    """Whether mayaHydra (or this module) has loaded hdCycles.dll. It may have no renderer yet:
    progress() tells."""
    return _dll() is not None


@lru_cache(maxsize=None)
def has_dlss():
    """Whether hdCycles.dll was built with the DLSS denoiser (the release is not): by the name of
    its class, without loading the DLL. The delegate itself checks the GPU and driver."""
    try:
        with open(_PATH, 'rb') as file, \
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return data.find(b'DLSSDenoiser') >= 0
    except OSError:
        return False


def stop():
    """Stop the Cycles render: it pauses where it is, the next draw (e.g. a viewport's) renders
    again. False with a delegate that cannot."""
    dll = _final_dll()
    return bool(dll and hasattr(dll, 'HdCyclesStopRender') and dll.HdCyclesStopRender())


def progress():
    """(state, sample, samples, progress) of the newest Cycles render: state 1 when it is done,
    0 while it renders, -1 without a render, -2 when it failed."""
    dll = _final_dll()
    if not dll:
        return (-1, 0, 0, 0.0)
    sample, samples, fraction = ctypes.c_int(), ctypes.c_int(), ctypes.c_float()
    state = dll.HdCyclesRenderProgress(ctypes.byref(sample), ctypes.byref(samples),
                                       ctypes.byref(fraction))
    return (state, sample.value, samples.value, fraction.value)


@contextmanager
def rendering(callback):
    """While rendering a final frame: yields an object whose arm(wait) goes before each draw,
    since mayaHydra may load hdCycles.dll only at the first one. It returns False while the DLL
    is not loaded. wait: the draw renders to completion, calling callback(sample, samples,
    fraction) about every 0.1 s, which returns 1 to stop waiting and must not raise."""
    # Keep the ctypes function alive while the delegate holds it.
    callback = _CALLBACK(callback)

    def arm(wait):
        dll = _final_dll()
        if not dll:
            return False
        dll.HdCyclesSetRenderCallback(callback if wait else _CALLBACK(0))
        return True

    try:
        yield SimpleNamespace(arm=arm)
    finally:
        arm(False)


def pixels():
    """Cycles' color AOV as a numpy array (height, width, RGBA), rows bottom-up, linear. None
    without an image."""
    import numpy
    dll = _final_dll()
    if not dll or not hasattr(dll, 'HdCyclesRenderPixels'):
        raise RuntimeError('Cycles: this hdCycles.dll cannot write batch images, update maCycles')
    width, height = ctypes.c_int(), ctypes.c_int()
    dll.HdCyclesRenderPixels(None, ctypes.byref(width), ctypes.byref(height))
    result = numpy.zeros((height.value, width.value, 4), numpy.float32)
    if not result.size or not dll.HdCyclesRenderPixels(
            result.ctypes.data, ctypes.byref(width), ctypes.byref(height)):
        return None
    return result


def write_image(path, pixels):
    """Write an array like pixels() returns to an image file as it is (OpenEXR: 32-bit floats)."""
    height, width = pixels.shape[:2]
    if not _final_dll().HdCyclesWriteImage(path.encode(), pixels.ctypes.data, width, height):
        raise RuntimeError('Cycles: cannot write %s' % path)


def final_aovs(names):
    """While rendering final frames with more passes than Hydra's (names of the delegate): yields
    write(path, ...), which writes the passes of the frame just rendered and returns their number,
    negative on errors. <RenderPass> in the path: a file per pass."""
    dll = _dll(load=True)
    if not dll or not hasattr(dll, 'HdCyclesSetFinalAovs'):
        return None
    return _final_aovs(dll, ' '.join(names).encode())


@contextmanager
def _final_aovs(dll, names):
    def write(path, half, skip_beauty=False, textures=False, signed_normals=False,
              compression='zip'):
        flags = ((1 if half else 0) | (2 if skip_beauty else 0) | (4 if textures else 0) |
                 (8 if signed_normals else 0))
        count = dll.HdCyclesWriteFinalAovs(path.encode(), flags, compression.encode())
        # Name the AOVs again for the next frame: each call renders them with its scene.
        dll.HdCyclesSetFinalAovs(names)
        return count

    dll.HdCyclesSetFinalAovs(names)
    try:
        yield write
    finally:
        dll.HdCyclesSetFinalAovs(None)


@contextmanager
def bake_uvs(points, uvs, faces):
    """While baking: the UVs to bake into, numpy arrays with the point (float32 x 3), UV
    (float32 x 2) and face (int32) of each face corner."""
    dll = _dll(load=True)
    if not dll or not hasattr(dll, 'HdCyclesSetBakeUVs'):
        raise RuntimeError('Cycles Bake: this hdCycles.dll cannot bake to files, update maCycles')
    dll.HdCyclesSetBakeUVs(points.ctypes.data, uvs.ctypes.data, faces.ctypes.data, len(faces))
    try:
        yield
    finally:
        dll.HdCyclesSetBakeUVs(None, None, None, 0)


def motion():
    """While rendering a frame with motion blur: holds the scene changes back and yields an object
    with capture(time, deformation), which records the scene at a time and returns the number of
    prims changed since the last call, and use(), which gives Cycles the recorded samples and
    returns the number of moving prims. Only for renderers that exist by then (progress())."""
    dll = _final_dll()
    if not dll or not hasattr(dll, 'HdCyclesMotionBegin'):
        return None
    return _motion(dll)


@contextmanager
def _motion(dll):
    # The draws of a capture only sync mayaHydra: no render to wait for.
    dll.HdCyclesSetRenderCallback(_CALLBACK(0))
    dll.HdCyclesMotionBegin()
    try:
        yield SimpleNamespace(capture=dll.HdCyclesMotionCapture,
                              use=lambda: dll.HdCyclesMotionEnd(1))
    finally:
        dll.HdCyclesMotionEnd(0)


@lru_cache(maxsize=None)
def _warn_once(text):
    om.MGlobal.displayWarning(text)


def set_prim_overrides(text):
    """Replace the light and object settings (overrides.py) with this JSON. False on errors, None
    while hdCycles.dll is not loaded or when it has none."""
    dll = _dll()
    if not dll:
        return None
    if not hasattr(dll, 'HdCyclesSetPrimOverrides'):
        _warn_once('Cycles: this hdCycles.dll has no light and object settings, update maCycles')
        return None
    return dll.HdCyclesSetPrimOverrides(text.encode('utf-8')) >= 0

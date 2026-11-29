# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Motion blur for final renders: camera, transforms and deformation.

mayaHydra gives Cycles one time sample per prim. For a frame with motion blur, Maya's scene is
evaluated at a few times over the shutter and drawn (mayaHydra syncs it), while hdCycles.dll
holds the changes back and records each prim's transform, points and instance transforms at that
time (HdCyclesMotionBegin / HdCyclesMotionCapture). HdCyclesMotionEnd(1) then gives Cycles the
recorded samples as motion steps of the frame, HdCyclesMotionEnd(0) the plain scene again.

The shutter is the render camera's Shutter Angle (or an override) in frames, centered on the
frame, starting or ending at it, like Blender's Position. Cost: one scene evaluation and draw (a
mayaHydra sync, no Cycles render) per Motion Sample, plus a resync of the moving prims.
"""

import ctypes
import math
from contextlib import contextmanager

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import GLOBALS, OVERRIDE, attr_name, get_setting, set_setting

ENABLE = 'maCyclesMotionBlur'
POSITION = 'maCyclesMotionPosition'
FROM_CAMERA = 'maCyclesShutterFromCamera'
SHUTTER = 'maCyclesShutter'
SAMPLES = 'maCyclesMotionSamples'
DEFORMATION = 'maCyclesMotionDeformation'
POSITIONS = ('Center', 'Start', 'End')
ROLLING_SHUTTER = [('None', 'none'), ('Top-Bottom', 'top')]
# Draws of one time before going on with what mayaHydra has (it can apply a change a draw late).
MAX_DRAWS = 3


def ensure_globals():
    """The motion blur settings, attributes of defaultRenderGlobals (saved with the scene)."""
    attrs = (
        (ENABLE, 'Motion Blur', dict(attributeType='bool', defaultValue=False)),
        (POSITION, 'Position', dict(attributeType='enum', enumName=':'.join(POSITIONS))),
        (FROM_CAMERA, 'Shutter from Camera', dict(attributeType='bool', defaultValue=True)),
        (SHUTTER, 'Shutter', dict(attributeType='double', minValue=0.0, softMaxValue=2.0,
                                  defaultValue=0.5)),
        (SAMPLES, 'Motion Samples', dict(attributeType='long', minValue=2, maxValue=9,
                                         defaultValue=3)),
        (DEFORMATION, 'Deformation', dict(attributeType='bool', defaultValue=True)),
    )
    for name, nice, flags in attrs:
        if not cmds.attributeQuery(name, node=GLOBALS, exists=True):
            cmds.addAttr(GLOBALS, longName=name, niceName=nice, **flags)


def _get(name):
    return cmds.getAttr('%s.%s' % (GLOBALS, name))


def shutter(camera):
    """(open, close) in frames relative to the frame, (0, 0) for no motion blur."""
    ensure_globals()
    if not _get(ENABLE):
        return (0.0, 0.0)
    length = _get(SHUTTER)
    if _get(FROM_CAMERA):
        selection = om.MSelectionList()
        selection.add(camera)
        path = selection.getDagPath(0)
        path.extendToShape()
        length = om.MFnCamera(path).shutterAngle / (2.0 * math.pi)  # radians, 360 = 1 frame
    position = POSITIONS[_get(POSITION)]
    if length <= 0.0:
        return (0.0, 0.0)
    if position == 'Start':
        return (0.0, length)
    if position == 'End':
        return (-length, 0.0)
    return (-0.5 * length, 0.5 * length)


def sample_times(open_, close, samples):
    """Times to evaluate the scene at: evenly spaced over the shutter, the frame (0) last, so
    Maya ends at the frame."""
    times = [open_ + (close - open_) * i / (samples - 1) for i in range(samples)]
    times = [t for t in times if abs(t) > 1e-6]
    return times + [0.0]


def motion_steps(samples):
    """Cycles' Motion Steps (2^steps + 1 times) for at least as many times as samples."""
    return max(1, int(math.ceil(math.log2(max(samples - 1, 1)))))


def _delegate():
    from .render import _delegate as delegate
    dll = delegate()
    if dll is None or not hasattr(dll, 'HdCyclesMotionBegin'):
        return None
    dll.HdCyclesMotionCapture.argtypes = [ctypes.c_float, ctypes.c_int]
    dll.HdCyclesMotionEnd.argtypes = [ctypes.c_int]
    return dll


def _log(text):
    from .render import _log as log
    if cmds.about(batch=True):
        log(text)
    else:
        om.MGlobal.displayInfo(text)


@contextmanager
def blur(camera, width, height, flags=None):
    """Motion blur for the renders of the current frame inside (render.render_frame), when the
    settings ask for it. Maya's current time is the frame again afterwards."""
    open_, close = shutter(camera)
    flags = flags or {}

    def draw():
        cmds.ogsRender(camera=camera, width=width, height=height, currentFrame=True, **flags)

    dll = None
    if close > open_:
        cmds.ogsRender(edit=True, activeRenderOverride=OVERRIDE)
        dll = _delegate()
        if dll is None:  # mayaHydra creates the render delegate at its first draw.
            draw()
            dll = _delegate()
    keys = ('cycles:integrator:motion_blur', 'shutter:open', 'shutter:close',
            'cycles:motion_steps', 'disableMotionBlur')
    if dll is None or not all(cmds.attributeQuery(attr_name(k), node=GLOBALS, exists=True)
                              for k in keys):
        if close > open_:
            om.MGlobal.displayWarning('Cycles: this hdCycles.dll has no motion blur for Maya, '
                                      'update maCycles')
        yield
        return
    from .render import _CALLBACK
    samples = _get(SAMPLES)
    deformation = int(bool(_get(DEFORMATION)))
    frame = cmds.currentTime(query=True)
    values = dict(zip(keys, (True, open_, close, motion_steps(samples), False)))
    undo = cmds.undoInfo(query=True, stateWithoutFlush=True)
    cmds.undoInfo(stateWithoutFlush=False)
    old = {key: get_setting(key) for key in values}
    # The draws below only sync mayaHydra: no render to wait for.
    dll.HdCyclesSetRenderCallback(_CALLBACK(0))
    dll.HdCyclesMotionBegin()
    try:
        draws = 0
        for time in sample_times(open_, close, samples):
            cmds.currentTime(frame + time)
            for _ in range(MAX_DRAWS):
                draw()
                draws += 1
                if dll.HdCyclesMotionCapture(time, deformation) <= 0:
                    break
        moving = dll.HdCyclesMotionEnd(1)
        for key, value in values.items():
            set_setting(key, value)
        _log('Cycles: motion blur %g..%g frames, %d moving prims (%d draws)'
             % (open_, close, moving, draws))
        yield
    finally:
        dll.HdCyclesMotionEnd(0)
        for key, value in old.items():
            set_setting(key, value)
        cmds.currentTime(frame)
        cmds.undoInfo(stateWithoutFlush=undo)


def controls():
    """The Motion Blur panel of the render settings, in the current layout."""
    from .settings import _control, _exists
    ensure_globals()
    cmds.frameLayout(label='Motion Blur', collapsable=True, marginWidth=6, marginHeight=4)
    for name, label in ((ENABLE, 'Motion Blur'), (POSITION, 'Position'),
                        (FROM_CAMERA, 'Shutter from Camera'), (SHUTTER, 'Shutter (frames)'),
                        (SAMPLES, 'Motion Samples'), (DEFORMATION, 'Deformation')):
        cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, name), label=label)
    if _exists('cycles:camera:rolling_shutter_type'):
        _control('cycles:camera:rolling_shutter_type', 'Rolling Shutter', ROLLING_SHUTTER)
        _control('cycles:camera:rolling_shutter_duration', 'Rolling Shutter Duration')
    cmds.text(label="Final renders. The shutter is the render camera's Shutter Angle (360 = one "
                    "frame) unless Shutter from Camera is off. Each motion sample evaluates the "
                    "scene once more per frame.", align='left', wordWrap=True)
    cmds.setParent('..')

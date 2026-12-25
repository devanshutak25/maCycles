# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Final frames with Cycles through ogsRender, for the Render View, sequences and batch renders
(render.py) and bakes (bake.py).

ogsRender draws once, while Cycles renders in its own thread: during these draws the delegate
(delegate.py) renders to completion, calling back with the progress (which can cancel), and tells
whether the frame is done or needs another draw (a resync after the first sync of a scene).
In the GUI a draw returns every second or so (a slice), so ogsRender shows the image while Cycles
renders. Final renders use the final sample count and denoising of the Cycles render settings, and
the depth of field of the render camera.

render() is one frame of a camera, render_frames() the frames of an animation with their AOVs.
A bake has no motion blur, camera or beauty image: it uses final_settings() and render_frame().
"""

import os
import time
from contextlib import contextmanager

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import GLOBALS, OVERRIDE, aovs, attr_name, delegate, ensure_globals, materials, motion, \
    overrides, setting_scope, settings

SAMPLES = 'maCyclesFinalSamples'
DENOISE = 'maCyclesFinalDenoise'
VIEWPORT = 'houdini:viewport'
# Background session for batch renders (a delegate setting of new sessions only).
RENDER_MODE = 'renderMode'
# Draws of one frame before giving up (render_frame).
MAX_DRAWS = 6
# Progressive GUI renders: the first image after this many seconds, then slices of a tenth of the
# time rendered so far (an ogsRender costs about 0.1 s), at most MAX_SLICE.
MIN_SLICE = 0.5
MAX_SLICE = 5.0


class Cancelled(Exception):
    pass


# Final render settings

def ensure_final_globals():
    """The final sample count and denoising, attributes of defaultRenderGlobals (saved with the
    scene, like mayaHydra's render settings)."""
    if not cmds.attributeQuery(SAMPLES, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=SAMPLES, niceName='Final Samples', attributeType='long',
                     minValue=1, softMaxValue=4096, defaultValue=256)
    if not cmds.attributeQuery(DENOISE, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=DENOISE, niceName='Final Denoise', attributeType='bool',
                     defaultValue=True)


def _camera_dof(camera):
    from .viewport import dof
    selection = om.MSelectionList()
    selection.add(camera)
    path = selection.getDagPath(0)
    path.extendToShape()
    return dof(path)


@contextmanager
def final_settings(camera, batch=False, extra=None):
    """Final samples, denoising and the render camera's depth of field for the delegate, and its
    final-frame path (houdini:viewport off: tiles, denoising at the end, final adaptive sampling
    and denoiser settings), the viewport settings again afterwards. Not in the undo queue.
    batch: a background session (renderMode batch), which only applies to a new delegate.
    extra: more settings, or other values for these (bake.py)."""
    if not ensure_globals():
        raise RuntimeError('Cycles: mayaHydra is not loaded')
    ensure_final_globals()
    aperture, focus = _camera_dof(camera)
    values = {
        'cycles:samples': cmds.getAttr('%s.%s' % (GLOBALS, SAMPLES)),
        'cycles:integrator:use_denoise': bool(cmds.getAttr('%s.%s' % (GLOBALS, DENOISE))),
        'cycles:camera:aperture_size': aperture,
        'cycles:camera:focal_distance': focus,
    }
    if cmds.attributeQuery(attr_name(VIEWPORT), node=GLOBALS, exists=True):
        values[VIEWPORT] = False
    if batch and cmds.attributeQuery(attr_name(RENDER_MODE), node=GLOBALS, exists=True):
        values[RENDER_MODE] = 'batch'
    values.update(extra or {})
    with setting_scope.temporary(values):
        # The frame of the animated seed: batch mode has no timeChanged events.
        settings.sync_frame()
        yield


# One frame

def render_frame(camera, width, height, report, progressive=None, **flags):
    """Render the current frame with ogsRender until Cycles is done, return the image path.

    report(sample, samples, fraction) is called about every 0.1 s while Cycles renders and
    returns True to cancel: Cycles stops and Cancelled is raised. flags go to ogsRender (layer,
    noRenderView).

    progressive(path): draws also return while Cycles renders (slices); ogsRender writes and shows
    the image so far, then this is called and the next draw waits again.

    mayaHydra applies some changes one draw late (a new camera, a new frame): a draw that
    rendered is followed by another one, until a draw finds the render done and unchanged. The
    first draw does not wait, so that the late changes come before the render that waits.

    A render that fails (e.g. out of GPU memory) raises RuntimeError and leaves no image.
    """
    state = {'cancelled': False, 'rendered': False, 'sliced': False, 'until': 0.0}
    start = time.time()

    def callback(sample, samples, fraction):
        state['rendered'] = True
        try:
            if report(sample, samples, fraction):
                state['cancelled'] = True
        except Exception as e:  # Exceptions cannot cross the delegate.
            om.MGlobal.displayWarning('Cycles: %s' % e)
            state['cancelled'] = True
        if state['cancelled']:
            return 1
        if progressive and time.time() > state['until']:
            state['sliced'] = True  # Stop waiting, Cycles renders on.
            return 1
        return 0

    cmds.ogsRender(edit=True, activeRenderOverride=OVERRIDE)
    path = None
    with delegate.rendering(callback) as rendering:
        draw = 0
        while draw < MAX_DRAWS:
            # mayaHydra loads hdCycles.dll at its first draw: set the callback before each one.
            loaded = rendering.arm(wait=draw > 0)
            if loaded:
                # Light and object settings, before the draw that renders.
                overrides.push(refresh=False)
            state['rendered'] = state['sliced'] = False
            state['until'] = time.time() + min(MAX_SLICE,
                                               max(MIN_SLICE, 0.1 * (time.time() - start)))
            path = cmds.ogsRender(camera=camera, width=width, height=height, currentFrame=True,
                                  **flags)
            if state['cancelled']:
                delegate.stop()
                raise Cancelled()
            if draw and delegate.progress()[0] == -2:
                if path and os.path.exists(path):  # ogsRender's, black or of an older render.
                    os.remove(path)
                raise RuntimeError('Cycles: the render of %s failed, no image written' % camera)
            if state['sliced']:
                progressive(path)
                continue  # The same render goes on: not another draw.
            if draw and loaded and not state['rendered'] and delegate.progress()[0] == 1:
                return path
            draw += 1
        om.MGlobal.displayWarning('Cycles: the render of %s did not finish' % camera)
        return path


@contextmanager
def _nothing_selected():
    """mayaHydra 0.8 (Maya 2027) draws selection highlights into ogsRender's images."""
    selected = cmds.ls(selection=True, long=True, ufeObjects=True)
    hilited = cmds.ls(hilite=True, long=True)
    if hilited:
        cmds.hilite(hilited, unHilite=True)
    if selected:
        cmds.select(clear=True)
    try:
        yield
    finally:
        if hilited:
            cmds.hilite(hilited)
        if selected:
            cmds.select(selected, noExpand=True)


def render(camera, width, height, report, progressive=None, write=None, batch=False, **flags):
    """A final render of the current frame with its settings and motion blur, returns the image
    path. write(path) is called while Cycles still has the render with these settings. The others
    are for final_settings (batch) and render_frame."""
    with final_settings(camera, batch=batch), _nothing_selected(), \
            motion.blur(camera, width, height, flags):
        path = render_frame(camera, width, height, report, progressive, **flags)
        if write:
            write(path)
    return path


# Frames of an animation

def _sync_frame():
    """What the viewport's callbacks do after a time change: no event loop runs between frames."""
    if materials.enabled():
        materials.sync_frame()
    overrides.sync_frame()
    settings.apply_changed()


def render_frames(frames, cameras, render_image, log, restore_time=True):
    """render_image(frame, camera), a render() of the caller, for each camera at each frame, and
    the AOV files of these images. log(text) reports the files."""
    current = cmds.currentTime(query=True)
    try:
        with aovs.final_aovs() as write_aovs:
            for frame in frames:
                cmds.currentTime(frame)
                _sync_frame()
                for camera in cameras:
                    render_image(frame, camera)
                    for path in write_aovs(camera, frame):
                        log('Cycles: frame %g %s: AOVs %s' % (frame, camera, path))
    finally:
        if restore_time:
            cmds.currentTime(current)

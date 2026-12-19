# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""What Cycles viewports need from Maya: textured display and the depth of field of the camera.

Maya gives mayaHydra the UVs of meshes only when the panel displays textures, so Cycles panels
are switched to textured display.

mayaHydra gives Hydra a focal length and film aperture that only keep the field of view, not the
lens size, so Cycles' aperture from them is far too small. The aperture radius and focus distance
of the camera of the Cycles viewport are sent instead, in Maya's internal units (cm, the units of
mayaHydra's scene), as the cycles:camera render settings.
"""

import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
import maya.cmds as cmds
from PySide6.QtCore import QTimer

from . import GLOBALS, OVERRIDE, apply_setting, attr_name, cycles_panels, defer, ensure_globals, \
    overrides, restart_viewports

APERTURE = 'cycles:camera:aperture_size'
FOCUS = 'cycles:camera:focal_distance'

_jobs = []
_panel_callbacks = {}
_camera_callbacks = {}
_state = {'last': None}
_restarting = set()


def dof(camera_path):
    """(aperture radius, focus distance) in cm of a Maya camera, a radius of 0 without DOF."""
    fn = om.MFnCamera(camera_path)
    node = om.MFnDependencyNode(camera_path.node())
    focus = node.findPlug('focusDistance', False).asMDistance().asCentimeters()
    if fn.isOrtho():
        return (0.0, focus)
    if fn.isDepthOfField:
        # Focal length in mm: radius = focal length / (2 f-stop)
        return (fn.focalLength * 0.1 / (2.0 * max(fn.fStop, 1e-3)), focus)
    # Arnold's depth of field: aperture radius in scene units
    if node.hasAttribute('aiEnableDOF') and node.findPlug('aiEnableDOF', False).asBool():
        return (node.findPlug('aiApertureSize', False).asMDistance().asCentimeters(), focus)
    return (0.0, focus)


def schedule(*_):
    # Every change queues an update, which does nothing when nothing changed.
    defer(update)


def update():
    panels = cycles_panels()
    if not panels:
        return
    # The light and object settings, once the panel's render delegate is loaded.
    overrides.push()
    untextured = [p for p in panels if not cmds.modelEditor(p, query=True, displayTextures=True)]
    if untextured:
        # mayaHydra keeps the render items without UVs when textures are turned on while it
        # renders, next to the new ones, and Cycles renders both: start again with textures.
        for panel in untextured:
            cmds.modelEditor(panel, edit=True, displayTextures=True)
        restart_viewports(untextured)
        return

    focus = cmds.getPanel(withFocus=True)
    panel = focus if focus in panels else panels[0]
    try:
        camera = omui.M3dView.getM3dViewFromModelPanel(panel).getCamera()
    except RuntimeError:
        return
    _watch_camera(camera)
    values = tuple(round(v, 6) for v in dof(camera))
    if values == _state['last'] or not ensure_globals():
        return
    _state['last'] = values
    for key, value in zip((APERTURE, FOCUS), values):
        # Through the API: no undo queue entries for what the camera already changed.
        selection = om.MSelectionList()
        selection.add('%s.%s' % (GLOBALS, attr_name(key)))
        selection.getPlug(0).setFloat(value)
        apply_setting(key)
    cmds.refresh()


def _watch_camera(path):
    # The camera attributes are on the shape, M3dView gives the transform.
    path = om.MDagPath(path)
    path.extendToShape()
    node = path.node()
    key = om.MObjectHandle(node).hashCode()
    if key not in _camera_callbacks:
        _camera_callbacks[key] = om.MNodeMessage.addAttributeChangedCallback(node, schedule)


def _watch_panels(*_):
    panels = set(cmds.getPanel(type='modelPanel') or [])
    for panel in list(_panel_callbacks):
        if panel not in panels:
            for callback in _panel_callbacks.pop(panel):
                _remove(callback)
    for panel in panels - set(_panel_callbacks):
        try:
            _panel_callbacks[panel] = [
                omui.MUiMessage.addCameraChangedCallback(panel, _camera_changed),
                omui.MUiMessage.add3dViewRenderOverrideChangedCallback(panel, _override_changed),
            ]
        except RuntimeError:
            pass
    for panel in panels:
        try:
            _watch_camera(omui.M3dView.getM3dViewFromModelPanel(panel).getCamera())
        except RuntimeError:
            pass
    schedule()


def _override_changed(panel, old, new, *_):
    schedule()
    if new == OVERRIDE and panel not in _restarting:
        # Maya loads file textures in the background and only then gives their meshes UVs, which
        # mayaHydra misses outside of topology changes: start once more when they are loaded.
        # shortcut: a fixed delay, find a texture loading event if 3 s is not enough.
        QTimer.singleShot(3000, lambda: _refresh_uvs(panel))


def _refresh_uvs(panel):
    if panel not in cycles_panels() or not cmds.ls(type=('file', 'aiImage')):
        return
    _restarting.add(panel)
    restart_viewports([panel])
    # After the restart, which is deferred too.
    defer(lambda: defer(lambda: _restarting.discard(panel)))


def _camera_changed(*_):
    # Watch the new camera of the panel too.
    defer(_watch_panels)


def _remove(callback):
    try:
        om.MMessage.removeCallback(callback)
    except RuntimeError:
        pass


def _scene_changed(*_):
    for callback in _camera_callbacks.values():
        _remove(callback)
    _camera_callbacks.clear()
    _state['last'] = None
    _watch_panels()


def startup():
    if cmds.about(batch=True):
        return
    _watch_panels()
    # A viewport switching to Cycles, a new panel, animated camera attributes, a new scene.
    _jobs.append(cmds.scriptJob(event=('modelEditorChanged', _watch_panels)))
    _jobs.append(cmds.scriptJob(event=('timeChanged', schedule)))
    for event in ('SceneOpened', 'NewSceneOpened'):
        _jobs.append(cmds.scriptJob(event=(event, _scene_changed)))


def shutdown():
    for job in _jobs:
        if cmds.scriptJob(exists=job):
            cmds.scriptJob(kill=job, force=True)
    del _jobs[:]
    for callback in sum(_panel_callbacks.values(), []) + list(_camera_callbacks.values()):
        _remove(callback)
    _panel_callbacks.clear()
    _camera_callbacks.clear()
    _state['last'] = None

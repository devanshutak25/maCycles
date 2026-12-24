# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles in Maya: the Hydra Cycles render delegate in mayaHydra's viewport.

mayaHydra keeps the render delegate settings as attributes of defaultRenderGlobals, saved with
the scene. This package adds a Cycles menu and render settings window on top of them, sends Maya
shading networks to Cycles as MaterialX documents and the depth of field of the viewport camera,
and registers the "cycles" renderer for final renders (render.py).
"""

from contextlib import contextmanager

import maya.cmds as cmds
import maya.mel as mel
import maya.utils

RENDERER = 'HdCyclesPlugin'
OVERRIDE = 'mayaHydraRenderOverride_' + RENDERER
GLOBALS = 'defaultRenderGlobals'
# Render setting attributes that changed since they were sent to the delegate (settings.py).
changed_settings = set()


def attr_name(key):
    """mayaHydra's attribute of a render setting ("cycles:samples")."""
    return RENDERER + '__' + key.replace(':', '_mtohns_')


@contextmanager
def keep_unmodified():
    """For changes of the plug-in's own: a scene without unsaved changes stays one, and undo does
    not reach them."""
    modified = cmds.file(query=True, modified=True)
    undo = cmds.undoInfo(query=True, stateWithoutFlush=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        yield
    finally:
        cmds.undoInfo(stateWithoutFlush=undo)
        if not modified:
            cmds.file(modified=False)


def ensure_globals():
    """Create the render setting attributes on defaultRenderGlobals. False without mayaHydra."""
    if not cmds.pluginInfo('mayaHydra', query=True, loaded=True):
        return False
    if not cmds.attributeQuery(attr_name('cycles:samples'), node=GLOBALS, exists=True):
        with keep_unmodified():
            mel.eval('mayaHydra -createRenderGlobals -r "%s"' % RENDERER)
    return True


def get_setting(key):
    return cmds.getAttr('%s.%s' % (GLOBALS, attr_name(key)))


def apply_setting(key):
    """Send the attribute of a setting to the render delegate."""
    mel.eval('mayaHydra -r "%s" -updateRenderGlobals "%s"' % (RENDERER, attr_name(key)))
    changed_settings.discard(attr_name(key))
    # mayaHydra also keeps the value as the user's default, for the first scene of later sessions.
    cmds.optionVar(remove=attr_name(key))


def set_setting(key, value):
    if not ensure_globals():
        return
    plug = '%s.%s' % (GLOBALS, attr_name(key))
    if value is None:  # getAttr of an empty string attribute
        value = ''
    if isinstance(value, str):
        cmds.setAttr(plug, value, type='string')
    elif isinstance(value, (tuple, list)):
        cmds.setAttr(plug, *value, type='double3')
    else:
        cmds.setAttr(plug, value)
    apply_setting(key)


def defer(function):
    """Call a function from the event loop, after the current command or callback.

    Not maya.utils.executeDeferred: Maya's idle queue waits while a Cycles viewport keeps
    redrawing, so material, camera and viewport updates would wait for the render to finish.
    """
    try:
        from PySide6.QtCore import QTimer
    except ImportError:  # Batch mode
        maya.utils.executeDeferred(function)
        return
    QTimer.singleShot(0, function)


from .panels import cycles_panels, restart_viewports  # They need the names above.


def startup():
    if not cmds.pluginInfo('mayaHydra', query=True, loaded=True):
        try:
            cmds.loadPlugin('mayaHydra', quiet=True)
        except RuntimeError as e:
            # The plug-in stays loaded: scenes with Cycles nodes need its node types.
            cmds.warning('Cycles: mayaHydra could not be loaded, Cycles cannot render: %s' % e)
    from . import color, materials, nodes, overrides, render, settings, viewport
    color.startup()
    settings.startup()
    nodes.startup()
    materials.startup()
    overrides.startup()
    viewport.startup()
    render.register()


def shutdown():
    from . import color, materials, nodes, overrides, render, settings, viewport
    render.deregister()
    viewport.shutdown()
    overrides.shutdown()
    materials.shutdown()
    nodes.shutdown()
    settings.shutdown()
    color.shutdown()

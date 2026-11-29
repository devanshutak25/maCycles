# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles in Maya: the Hydra Cycles render delegate in mayaHydra's viewport.

mayaHydra keeps the render delegate settings as attributes of defaultRenderGlobals, saved with
the scene. This package adds a Cycles menu and render settings window on top of them, sends Maya
shading networks to Cycles as MaterialX documents and the depth of field of the viewport camera,
and registers the "cycles" renderer for final renders (render.py).
"""

import maya.cmds as cmds
import maya.mel as mel
import maya.utils

RENDERER = 'HdCyclesPlugin'
OVERRIDE = 'mayaHydraRenderOverride_' + RENDERER
GLOBALS = 'defaultRenderGlobals'


def attr_name(key):
    """mayaHydra's attribute of a render setting ("cycles:samples")."""
    return RENDERER + '__' + key.replace(':', '_mtohns_')


def ensure_globals():
    """Create the render setting attributes on defaultRenderGlobals. False without mayaHydra."""
    if not cmds.pluginInfo('mayaHydra', query=True, loaded=True):
        return False
    if not cmds.attributeQuery(attr_name('cycles:samples'), node=GLOBALS, exists=True):
        mel.eval('mayaHydra -createRenderGlobals -r "%s"' % RENDERER)
    return True


def get_setting(key):
    return cmds.getAttr('%s.%s' % (GLOBALS, attr_name(key)))


def apply_setting(key):
    """Send the attribute of a setting to the render delegate."""
    mel.eval('mayaHydra -r "%s" -updateRenderGlobals "%s"' % (RENDERER, attr_name(key)))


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


def cycles_panels():
    """Model panels rendering with Cycles."""
    return [p for p in cmds.getPanel(type='modelPanel') or []
            if cmds.modelEditor(p, query=True, rendererOverrideName=True) == OVERRIDE]


def restart_viewports(panels=None):
    """Switch Cycles viewports off and on: a new render delegate, for the device setting."""
    panels = cycles_panels() if panels is None else panels
    for panel in panels:
        cmds.modelEditor(panel, edit=True, rendererOverrideName='')

    def restart():
        for panel in panels:
            if cmds.modelPanel(panel, exists=True):
                cmds.modelEditor(panel, edit=True, rendererOverrideName=OVERRIDE)
    # Once mayaHydra has released the render delegate.
    defer(restart)


def startup():
    if not cmds.pluginInfo('mayaHydra', query=True, loaded=True):
        cmds.loadPlugin('mayaHydra', quiet=True)
    from . import materials, nodes, overrides, render, settings, viewport
    settings.startup()
    nodes.startup()
    materials.startup()
    overrides.startup()
    viewport.startup()
    render.register()


def shutdown():
    from . import materials, nodes, overrides, render, settings, viewport
    render.deregister()
    viewport.shutdown()
    overrides.shutdown()
    materials.shutdown()
    nodes.shutdown()
    settings.shutdown()

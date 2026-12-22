# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""When Cycles viewport panels start, restart and try again.

mayaHydra misses some changes while it renders, a new start of the panel is the only way to get
them. Only this module switches a panel off and on and knows the delays that takes.
"""

import maya.cmds as cmds

from . import OVERRIDE, defer

# Panels switched off by a restart that are not on again yet
_off = set()
# The last start of a panel that waits for its UV refresh
_starts = {}
# Panels started again by the UV refresh, which needs no other one
_refreshing = set()
# Functions that wait in retry()
_retries = set()


def _after(milliseconds, function):
    from PySide6.QtCore import QTimer  # Not in batch mode, which has no panels
    QTimer.singleShot(milliseconds, function)


def cycles_panels():
    """Model panels rendering with Cycles."""
    return [p for p in cmds.getPanel(type='modelPanel') or []
            if cmds.modelEditor(p, query=True, rendererOverrideName=True) == OVERRIDE]


def restart_viewports(panels=None):
    """Switch Cycles viewports off and on: a new render delegate, for the device setting."""
    # A panel that is off already starts once, with the changes of both restarts.
    panels = [p for p in (cycles_panels() if panels is None else panels) if p not in _off]
    for panel in panels:
        cmds.modelEditor(panel, edit=True, rendererOverrideName='')
    _off.update(panels)

    def restart():
        _off.difference_update(panels)
        for panel in panels:
            if cmds.modelPanel(panel, exists=True):
                cmds.modelEditor(panel, edit=True, rendererOverrideName=OVERRIDE)
    # Once mayaHydra has released the render delegate.
    defer(restart)


def restart_untextured():
    """Turn textures on in the Cycles panels without them. True when that restarts panels."""
    untextured = [p for p in cycles_panels()
                  if not cmds.modelEditor(p, query=True, displayTextures=True)]
    if not untextured:
        return False
    # mayaHydra keeps the render items without UVs when textures are turned on while it
    # renders, next to the new ones, and Cycles renders both: start again with textures.
    for panel in untextured:
        cmds.modelEditor(panel, edit=True, displayTextures=True)
    restart_viewports(untextured)
    return True


def started(panel):
    """A panel was switched to Cycles, by the user or by a restart."""
    if panel in _refreshing:
        return
    # Maya loads file textures in the background and only then gives their meshes UVs, which
    # mayaHydra misses outside of topology changes: start once more when they are loaded.
    # shortcut: a fixed delay, find a texture loading event if 3 s is not enough.
    start = _starts[panel] = object()
    _after(3000, lambda: _refresh_uvs(panel, start))


def _refresh_uvs(panel, start):
    if _starts.get(panel) is not start:
        return  # Started again during the delay: the refresh of that start is still to come.
    del _starts[panel]
    if panel not in cycles_panels() or not cmds.ls(type=('file', 'aiImage')):
        return
    _refreshing.add(panel)
    restart_viewports([panel])
    # After the restart, which is deferred too.
    defer(lambda: defer(lambda: _refreshing.discard(panel)))


def retry(function):
    """Call a function that needs the render delegate again in 1 s, if a Cycles panel is to load
    the delegate."""
    if function in _retries or cmds.about(batch=True) or not cycles_panels():
        return

    def call():
        _retries.discard(function)
        function()
    _retries.add(function)
    _after(1000, call)

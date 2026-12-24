# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Maya plug-in of Cycles for Maya: Cycles menu, render settings, materials and camera sync for
the mayaHydra viewport. The render delegate itself is a Hydra plug-in loaded by mayaHydra."""

import os
import re

import maya.api.OpenMaya as om


def maya_useNewAPI():
    pass


def _version():
    """The version in this module's maCycles.mod, its only source."""
    import maCycles
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(maCycles.__file__))))
    with open(os.path.join(root, 'maCycles.mod')) as file:
        return re.search(r'maCycles (\S+)', file.read()).group(1)


def initializePlugin(plugin):
    fn = om.MFnPlugin(plugin, 'maCycles', _version(), 'Any')
    import maCycles
    import maCycles.nodes
    import maCycles.script
    maCycles.nodes.register(fn)
    maCycles.script.register(fn)
    maCycles.startup()


def uninitializePlugin(plugin):
    import maCycles
    import maCycles.nodes
    import maCycles.script
    maCycles.shutdown()
    maCycles.script.deregister(om.MFnPlugin(plugin))
    maCycles.nodes.deregister(om.MFnPlugin(plugin))

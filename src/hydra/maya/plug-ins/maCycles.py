# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Maya plug-in of Cycles for Maya: Cycles menu, render settings, materials and camera sync for
the mayaHydra viewport. The render delegate itself is a Hydra plug-in loaded by mayaHydra."""

import maya.api.OpenMaya as om


def maya_useNewAPI():
    pass


def initializePlugin(plugin):
    fn = om.MFnPlugin(plugin, 'Blender Foundation', '0.1.0', 'Any')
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

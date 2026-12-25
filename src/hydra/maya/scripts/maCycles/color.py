# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Maya's color management in Cycles: Cycles renders in the rendering space of the scene.

Maya reads rendered pixels, colors of attributes and colors of lights as rendering space values.
So Cycles gets Maya's OpenColorIO configuration, with the rendering space as its scene linear
role, which it converts textures, blackbody and sky colors to.

It is set in Cycles' own OpenColorIO library, not with the OCIO environment variable, which other
plug-ins and the processes Maya starts would see too, and which the library reads only once.
"""

import ctypes
import os

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import defer, delegate, restart_viewports
from .watcher import remove

LIBRARY = 'OpenColorIO_2_5.dll'
_NAMESPACE = 'OpenColorIO_v2_5'
_CONFIG = '?AV?$shared_ptr@$$CBVConfig@%s@@@std@@' % _NAMESPACE

_callbacks = []
# The configuration file and rendering space Cycles has, None without color management. Not set
# yet: a user's OCIO variable, or none.
_current = ()
_scheduled = False


class _SharedPtr(ctypes.Structure):
    _fields_ = [('object', ctypes.c_void_p), ('count', ctypes.c_void_p)]


def config_path():
    """The OpenColorIO configuration of Maya (also the one of a user's OCIO variable)."""
    path = cmds.colorManagementPrefs(query=True, configFilePath=True)
    if not path or not cmds.colorManagementPrefs(query=True, cmConfigFileEnabled=True):
        path = '<MAYA_RESOURCES>/OCIO-configs/Maya2022-default/config.ocio'
    resources = os.path.join(os.environ['MAYA_LOCATION'], 'resources')
    return os.path.expandvars(path.replace('<MAYA_RESOURCES>', resources))


def _library():
    """The OpenColorIO library of hdCycles.dll, which finds it by name when it is loaded."""
    kernel32 = ctypes.windll.kernel32
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    handle = kernel32.GetModuleHandleW(LIBRARY)
    if handle:
        return ctypes.CDLL(LIBRARY, handle=handle)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return ctypes.CDLL(os.path.join(root, LIBRARY))


def _set_config(path, scene_linear):
    """OpenColorIO's SetCurrentConfig with a configuration file (None: the raw one) and its scene
    linear role.

    Float images without a color space (HDRIs) are scene linear like with Maya's file rules: the
    default role of the configuration, which Cycles takes without default_float, is sRGB.

    The C++ functions return shared pointers through their first argument, after `this`. The
    references are never released: a few configurations per session."""
    library = _library()

    def call(name, *args):
        function = library[name]
        function.restype = None
        function(*args)

    config = _SharedPtr()
    if path is None:
        call('?CreateRaw@Config@%s@@SA%sXZ' % (_NAMESPACE, _CONFIG), ctypes.byref(config))
    else:
        file = _SharedPtr()
        call('?CreateFromFile@Config@%s@@SA%sPEBD@Z' % (_NAMESPACE, _CONFIG),
             ctypes.byref(file), path.encode('utf-8'))
        call('?createEditableCopy@Config@%s@@QEBA?AV?$shared_ptr@VConfig@%s@@@std@@XZ'
             % (_NAMESPACE, _NAMESPACE), ctypes.c_void_p(file.object), ctypes.byref(config))
        for role in (b'scene_linear', b'default_float'):
            call('?setRole@Config@%s@@QEAAXPEBD0@Z' % _NAMESPACE, ctypes.c_void_p(config.object),
                 role, scene_linear.encode('utf-8'))
    call('?SetCurrentConfig@%s@@YAXAEBV?$shared_ptr@$$CBVConfig@%s@@@std@@@Z'
         % (_NAMESPACE, _NAMESPACE), ctypes.byref(config))


def sync(*_, final=False):
    """Give Cycles the color management of the scene. True when it changed. A failure is a warning,
    for final renders an error, and the next call tries again."""
    global _current
    wanted = None  # Without color management, colors and textures are used as they are.
    if cmds.colorManagementPrefs(query=True, cmEnabled=True):
        wanted = (config_path(), cmds.colorManagementPrefs(query=True, renderingSpaceName=True))
    if wanted == _current:
        return False
    try:
        delegate.stop()  # A running render reads its textures with the old configuration.
        _set_config(*(wanted or (None, None)))
    except (OSError, AttributeError, RuntimeError) as e:  # C++ exceptions, missing functions
        text = 'Cycles: no color management, colors will be wrong (%s: %s)' % (wanted, e)
        if final:
            raise RuntimeError(text) from e
        om.MGlobal.displayWarning(text)
        return False
    _current = wanted
    return True


def _changed(*_):
    """The preferences changed, with several messages for one change."""
    global _scheduled
    if not _scheduled:
        _scheduled = True
        defer(_update)


def _update():
    global _scheduled
    _scheduled = False
    if _callbacks and sync():
        from . import materials, overrides
        if materials.enabled():
            materials.sync_all()  # Texture color spaces are off without color management.
        overrides.sync_frame()  # Those of light textures too.
        restart_viewports()  # Cycles converts textures when it loads them.


def startup():
    # At once, before a viewport draws the new scene.
    for message in (om.MSceneMessage.kAfterOpen, om.MSceneMessage.kAfterNew):
        _callbacks.append(om.MSceneMessage.addCallback(message, sync))
    for event in om.MEventMessage.getEventNames():
        if event.startswith('colorMgt'):
            _callbacks.append(om.MEventMessage.addEventCallback(event, _changed))
    sync()


def shutdown():
    for callback in _callbacks:
        remove(callback)
    del _callbacks[:]

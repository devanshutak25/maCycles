# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Render settings and attributes changed for a while, e.g. for a final render.

temporary() puts the old values back at its end. A Maya that dies inside it cannot, and the values
can outlive it in two places, each with a record of the old ones written beside them: the scene
(saved meanwhile, or by Maya's crash recovery) in its fileInfo, and the user's defaults for new
scenes, which mayaHydra makes of every setting change, in an optionVar (both reach userPrefs.mel
only when Maya's interface saves its preferences or exits normally). apply_setting now removes these
defaults: that record matters for preferences of earlier versions. repair() reads the records.
"""

import ctypes
import json
import os
from contextlib import contextmanager

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import GLOBALS, attr_name, ensure_globals, get_setting, set_setting

RECORD = 'maCyclesTemporarySettings'
# The scopes open in this Maya, outermost first, as recorded.
_scopes = []


def _is_plug(name):
    return '.' in name  # No render setting has a dot.


def _get(name):
    return cmds.getAttr(name) if _is_plug(name) else get_setting(name)


def _set(name, value):
    if not _is_plug(name):
        set_setting(name, value)
    elif value is None or isinstance(value, str):  # getAttr of an empty string attribute
        cmds.setAttr(name, value or '', type='string')
    else:
        cmds.setAttr(name, value)


def _get_default(var):
    return cmds.optionVar(query=var) if cmds.optionVar(exists=var) else None


def _set_default(var, value):
    if value is None:
        cmds.optionVar(remove=var)
    elif isinstance(value, str):
        cmds.optionVar(stringValue=(var, value))
    elif isinstance(value, int):
        cmds.optionVar(intValue=(var, value))
    else:
        cmds.optionVar(floatValue=(var, value))


def _restore(values, setter):
    """The last change first. A value that cannot be restored does not keep the others."""
    for name, value in reversed(list(values.items())):
        try:
            setter(name, value)
        except Exception as e:
            om.MGlobal.displayWarning('Cycles: could not restore %s: %s' % (name, e))


def _started(pid):
    """Creation time of a running process, else None: Windows uses process ids again."""
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    handle = ctypes.c_void_p(handle)
    code = ctypes.c_ulong()
    times = [ctypes.c_uint64() for _ in range(4)]  # Creation, exit, kernel, user.
    ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and \
        kernel32.GetProcessTimes(handle, *map(ctypes.byref, times))
    kernel32.CloseHandle(handle)
    return times[0].value if ok and code.value == 259 else None  # STILL_ACTIVE


def _read(text):
    # Hexadecimal: fileInfo returns quotes escaped.
    try:
        return json.loads(bytes.fromhex(text or ''))
    except ValueError:
        return []


def _write(scopes, others):
    """Record this Maya's scopes in the scene, and after those of others in the user's defaults."""
    if scopes:
        cmds.fileInfo(RECORD, json.dumps(scopes).encode().hex())
    else:
        cmds.fileInfo(remove=RECORD)
    _set_default(RECORD, json.dumps(others + scopes).encode().hex() if others + scopes else None)


def _others():
    """The recorded scopes of other processes in the user's defaults."""
    own = [os.getpid(), _started(os.getpid())]
    return [s for s in _read(_get_default(RECORD)) if s['process'] != own]


@contextmanager
def temporary(settings=None, plugs=None):
    """Change render settings ({key: value}) and attributes ({'node.attr': value}), with the old
    values again at the end. Undo is off inside: nothing of it is in the undo queue."""
    values = dict(settings or {}, **(plugs or {}))
    undo = cmds.undoInfo(query=True, stateWithoutFlush=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        if not values:
            yield
            return
        old = {name: _get(name) for name in values}
        others = _others()
        _scopes.append({
            'process': [os.getpid(), _started(os.getpid())], 'values': old,
            'defaults': {attr_name(key): _get_default(attr_name(key)) for key in settings or {}}})
        try:
            _write(_scopes, others)
            for name, value in values.items():
                _set(name, value)
            yield
        finally:
            _restore(old, _set)
            _scopes.pop()
            _write(_scopes, others)
    finally:
        cmds.undoInfo(stateWithoutFlush=undo)


def repair():
    """Put back what a Maya that died in temporary() left in the user's defaults and in this
    scene. Not the defaults while that Maya still runs: it restores them itself."""
    if _scopes:
        return
    alive, others = [], _others()
    for scope in reversed(others):
        if _started(scope['process'][0]) == scope['process'][1]:
            alive.insert(0, scope)
        else:
            if not cmds.file(query=True, sceneName=True) and ensure_globals():
                # A new scene: mayaHydra made its settings from the defaults when it was loaded.
                _restore({k: v for k, v in scope['values'].items() if not _is_plug(k)}, _set)
            _restore(scope['defaults'], _set_default)
    scene = _read((cmds.fileInfo(RECORD, query=True) or [''])[0])
    if not ensure_globals():  # The records stay for later.
        return
    for scope in reversed(scene):
        _restore(scope['values'], _set)
    # Scenes and defaults of versions without records: only final renders set the first two
    # (viewports would stay on the final-frame path: no depth for Maya's grid, tiles), only bakes
    # the object.
    for key, value in (('houdini:viewport', True), ('renderMode', ''), ('cycles:bake_object', '')):
        if cmds.attributeQuery(attr_name(key), node=GLOBALS, exists=True) and \
                (get_setting(key) or type(value)()) != value:
            set_setting(key, value)
    if scene or len(alive) < len(others):  # fileInfo marks the scene as changed.
        _write([], alive)

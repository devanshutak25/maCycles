# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Render passes (AOVs) of final renders: Render Sequence and batch renders write them to OpenEXR
files next to the beauty image, all in one multi-layer EXR or one file per pass.

mayaHydra binds only Hydra's color and depth AOVs. hdCycles.dll exports two functions for that,
called with ctypes: HdCyclesSetFinalAovs names the passes final frames render besides the Hydra
AOVs, HdCyclesWriteFinalAovs writes them once a frame is done. The passes, the file layout and
the EXR settings are attributes of defaultRenderGlobals (saved with the scene), in the AOVs frame
of the Cycles tab of the Render Settings.
"""

import ctypes
import os
from contextlib import contextmanager

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import GLOBALS

PASSES_ATTR = 'maCyclesAovs'
FILES_ATTR = 'maCyclesAovFiles'
HALF_ATTR = 'maCyclesAovHalf'
COMPRESSION_ATTR = 'maCyclesAovCompression'
LEVELS_ATTR = 'maCyclesCryptoLevels'

FILES = ('Multi-Layer EXR', 'One File per Pass')
COMPRESSIONS = ('zip', 'piz', 'dwaa', 'dwab', 'zips', 'rle', 'b44', 'none')
TOKEN = '<RenderPass>'

# (frame label, [(key, label)]): the keys are the delegate's pass names (Cycles pass names)
# except the ones NAMES expands.
PASSES = (
    ('Light', (
        ('diffuse_direct', 'Diffuse Direct'), ('diffuse_indirect', 'Diffuse Indirect'),
        ('diffuse_color', 'Diffuse Color'),
        ('glossy_direct', 'Glossy Direct'), ('glossy_indirect', 'Glossy Indirect'),
        ('glossy_color', 'Glossy Color'),
        ('transmission_direct', 'Transmission Direct'),
        ('transmission_indirect', 'Transmission Indirect'),
        ('transmission_color', 'Transmission Color'),
        ('volume_direct', 'Volume Direct'), ('volume_indirect', 'Volume Indirect'),
        ('emission', 'Emission'), ('background', 'Environment'), ('ao', 'Ambient Occlusion'),
        ('shadow_catcher', 'Shadow Catcher'), ('lightgroups', 'Light Groups'),
    )),
    ('Data', (
        ('depth', 'Z'), ('mist', 'Mist'), ('position', 'Position'), ('normal', 'Normal'),
        ('uv', 'UV'), ('object_index', 'Object Index'), ('material_index', 'Material Index'),
        ('denoising', 'Denoising Data'), ('combined_noisy', 'Noisy Image'),
    )),
    # Written with Outlines on in the render settings, the last three with Line Types to AOVs.
    ('Outlines', (
        ('outline', 'Outline'), ('outline_contour', 'Contour'), ('outline_crease', 'Crease'),
        ('outline_depth', 'Depth'),
    )),
    ('Cryptomatte', (
        ('crypto_object', 'Object'), ('crypto_material', 'Material'), ('crypto_asset', 'Asset'),
    )),
)
NAMES = {
    'denoising': ('denoising_normal', 'denoising_albedo', 'denoising_depth'),
}
CRYPTOMATTE = {'crypto_object': 'CryptoObject', 'crypto_material': 'CryptoMaterial',
               'crypto_asset': 'CryptoAsset'}


# Settings

def ensure_globals():
    if not cmds.attributeQuery(PASSES_ATTR, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=PASSES_ATTR, niceName='AOVs', dataType='string')
    if not cmds.attributeQuery(FILES_ATTR, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=FILES_ATTR, niceName='AOV Files', attributeType='enum',
                     enumName=':'.join(FILES))
    if not cmds.attributeQuery(HALF_ATTR, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=HALF_ATTR, niceName='Half Float', attributeType='bool',
                     defaultValue=True)
    if not cmds.attributeQuery(COMPRESSION_ATTR, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=COMPRESSION_ATTR, niceName='EXR Compression',
                     attributeType='enum', enumName=':'.join(COMPRESSIONS))
    if not cmds.attributeQuery(LEVELS_ATTR, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=LEVELS_ATTR, niceName='Cryptomatte Levels',
                     attributeType='long', minValue=2, maxValue=16, defaultValue=6)


def _get(attr):
    return cmds.getAttr('%s.%s' % (GLOBALS, attr))


def enabled():
    """The keys of the enabled passes."""
    if not cmds.attributeQuery(PASSES_ATTR, node=GLOBALS, exists=True):
        return []
    return (_get(PASSES_ATTR) or '').split()


def set_enabled(keys):
    ensure_globals()
    cmds.setAttr('%s.%s' % (GLOBALS, PASSES_ATTR), ' '.join(keys), type='string')


def delegate_names(keys):
    """The delegate's pass names of enabled pass keys, the beauty first."""
    names = ['combined']
    levels = _get(LEVELS_ATTR) if cmds.attributeQuery(LEVELS_ATTR, node=GLOBALS,
                                                      exists=True) else 6
    for key in keys:
        if key in CRYPTOMATTE:
            # Two levels per layer, like Blender
            names += ['%s%02d' % (CRYPTOMATTE[key], i) for i in range((levels + 1) // 2)]
        else:
            names += NAMES.get(key, (key,))
    return names


# The delegate

def _dll():
    """hdCycles.dll of this module (loaded here when mayaHydra did not load it yet: the AOVs must
    be set before the first draw that renders), else None."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), 'hydra', 'hdCycles.dll')
    try:
        dll = ctypes.CDLL(path)
    except OSError:
        return None
    if not hasattr(dll, 'HdCyclesSetFinalAovs'):
        return None
    dll.HdCyclesSetFinalAovs.argtypes = [ctypes.c_char_p]
    dll.HdCyclesWriteFinalAovs.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p]
    dll.HdCyclesWriteFinalAovs.restype = ctypes.c_int
    return dll


def image_path(camera, frame, per_pass):
    """The EXR path of the AOVs of a frame: Maya's image file name of the render settings (images
    folder, prefix, frame padding) with the .exr extension. One file per pass keeps <RenderPass>
    for the delegate to replace (added to the prefix if it has none), a multi-layer EXR replaces
    it like Maya does for the beauty."""
    plugs = {'imageFilePrefix': 'string', 'imfPluginKey': 'string', 'imageFormat': None}
    old = {name: cmds.getAttr('%s.%s' % (GLOBALS, name)) for name in plugs}
    prefix = old['imageFilePrefix'] or ''
    if per_pass and TOKEN not in prefix:
        prefix = (prefix or '<Scene>') + '_' + TOKEN
    padding = cmds.getAttr('%s.extensionPadding' % GLOBALS)
    # shortcut: fractional frames get the integer frame number; use Maya's frame formatting if
    # sub-frame renders need AOVs.
    number = '%0*d' % (padding, int(round(frame)))
    undo = cmds.undoInfo(query=True, stateWithoutFlush=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        values = {'imageFilePrefix': prefix, 'imfPluginKey': 'exr', 'imageFormat': 51}
        for name, value in values.items():
            if plugs[name]:
                cmds.setAttr('%s.%s' % (GLOBALS, name), value, type=plugs[name])
            else:
                cmds.setAttr('%s.%s' % (GLOBALS, name), value)
        path = cmds.renderSettings(genericFrameImageName=number, fullPath=True,
                                   leaveUnmatchedTokens=True, camera=camera)[0]
    finally:
        for name, value in old.items():
            if plugs[name]:
                cmds.setAttr('%s.%s' % (GLOBALS, name), value or '', type=plugs[name])
            else:
                cmds.setAttr('%s.%s' % (GLOBALS, name), value)
        cmds.undoInfo(stateWithoutFlush=undo)
    return path if per_pass else path.replace(TOKEN, '')


@contextmanager
def final_aovs():
    """While rendering frames that write their AOVs: yields write(camera, frame), which writes
    the AOVs of the frame just rendered and returns the file paths (a callable doing nothing
    without AOVs)."""
    keys = enabled()
    dll = _dll() if keys else None
    if keys and not dll:
        om.MGlobal.displayWarning('Cycles: this hdCycles.dll cannot render AOVs, update maCycles')
    if not dll:
        yield lambda camera, frame: []
        return
    per_pass = _get(FILES_ATTR) == 1
    flags = (1 if _get(HALF_ATTR) else 0) | (2 if per_pass else 0)
    compression = COMPRESSIONS[_get(COMPRESSION_ATTR)].encode()
    names = ' '.join(delegate_names(keys))

    def write(camera, frame):
        path = image_path(camera, frame, per_pass)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        count = dll.HdCyclesWriteFinalAovs(path.encode(), flags, compression)
        if count < 0:
            raise RuntimeError('Cycles: could not write the AOVs to %s' % path)
        # Name the AOVs again for the next frame: each call renders them with its scene.
        dll.HdCyclesSetFinalAovs(names.encode())
        return [path] if count else []

    dll.HdCyclesSetFinalAovs(names.encode())
    try:
        yield write
    finally:
        dll.HdCyclesSetFinalAovs(None)


# UI: the AOVs frame of the Cycles tab

def _toggle(key, on):
    keys = [k for k in enabled() if k != key]
    if on:
        keys.append(key)
    set_enabled(keys)


def controls():
    """The AOVs frame, in the current layout."""
    ensure_globals()
    keys = enabled()
    cmds.frameLayout(label='AOVs', collapsable=True, collapse=not keys, marginWidth=6,
                     marginHeight=4)
    for label, passes in PASSES:
        cmds.text(label=label, align='left', font='boldLabelFont')
        cmds.rowColumnLayout(numberOfColumns=3, columnWidth=[(1, 150), (2, 150), (3, 150)])
        for key, name in passes:
            cmds.checkBox(label=name, value=key in keys,
                          changeCommand=lambda on, key=key: _toggle(key, on))
        cmds.setParent('..')
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, LEVELS_ATTR), label='Cryptomatte Levels')
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, FILES_ATTR), label='Files')
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, HALF_ATTR), label='Half Float')
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, COMPRESSION_ATTR), label='Compression')
    cmds.text(label='Render Sequence and batch renders write the beauty and these passes to '
                    'OpenEXR: one multi-layer file named like the image, or one file per pass '
                    '(<RenderPass> in the File Name Prefix, else added to it). Light Groups: '
                    'every light group of the scene\'s lights. Outlines: black unless Cycles > '
                    'Render Settings > Outlines is on (Contour, Crease and Depth also need its '
                    'Line Types to AOVs).', align='left', wordWrap=True)
    cmds.setParent('..')

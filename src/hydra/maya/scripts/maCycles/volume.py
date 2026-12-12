# SPDX-FileCopyrightText: 2026 Devanshu Tak
#
# SPDX-License-Identifier: Apache-2.0

"""OpenVDB volumes in Maya, as a USD stage.

Maya has no VDB node, and mayaHydra passes nothing of an aiVolume to the render delegate. USD
volumes do reach Cycles: create() makes a MayaUSD stage with a Volume prim that reads the grids of
a .vdb file or a file sequence, shaded by a Principled Volume. The shader is a USD prim of the
stage, edited in the Attribute Editor like any other.
"""

import os
import re
import struct

import maya.api.OpenMaya as om
import maya.cmds as cmds

MAGIC = 0x56444220


def grid_names(path):
    """Names of the grids of an OpenVDB file, from its header."""
    with open(path, 'rb') as f:
        def read(format):
            return struct.unpack('<' + format, f.read(struct.calcsize(format)))[0]

        def string():
            return f.read(read('I')).decode('utf-8', 'replace')

        try:
            if read('q') != MAGIC:
                raise RuntimeError('Not an OpenVDB file: %s' % path)
            version = read('I')
            if version < 222:
                raise RuntimeError('OpenVDB file version %d is not supported: %s' % (version, path))
            f.seek(4 + 4, 1)  # library version
            has_offsets = read('B')
            f.seek(36, 1)  # UUID
            for _ in range(read('I')):  # file metadata
                string(), string()
                f.seek(read('I'), 1)
            names = []
            for _ in range(read('i')):
                name = string()
                string(), string()  # grid type, instance parent
                f.seek(8 + 8, 1)  # grid and block offsets
                end = read('q')
                names.append(name.split('\x1e')[0])  # grids of one name have a number appended
                if not has_offsets:
                    break  # shortcut: only the first grid of files written to a stream
                f.seek(end)
        except struct.error:
            raise RuntimeError('Truncated OpenVDB file: %s' % path)
    return list(dict.fromkeys(names))


def sequence(path):
    """{frame: file} of the file sequence of a path (smoke.0012.vdb or smoke.####.vdb), {} for a
    single file."""
    folder, name = os.path.split(path)
    match = re.match(r'(.*?)(\d+|#+)(\.vdb)$', name, re.I)
    if not match or not os.path.isdir(folder):
        return {}
    pattern = re.compile(re.escape(match.group(1)) + r'(\d+)' + re.escape(match.group(3)) + '$',
                         re.I)
    frames = {}
    for other in os.listdir(folder):
        found = pattern.match(other)
        if found:
            frames[int(found.group(1))] = folder + '/' + other
    return frames if len(frames) > 1 or '#' in name else {}


def author(stage, path, name='volume'):
    """Volume prim with the grids of a .vdb file or sequence and its material in a USD stage."""
    from pxr import Sdf, Tf, UsdGeom, UsdShade, UsdVol

    path = path.replace('\\', '/')
    frames = sequence(path)
    first = frames[min(frames)] if frames else path
    if not os.path.isfile(first):
        raise RuntimeError('Volume file not found: %s' % path)
    grids = grid_names(first)
    if not grids:
        raise RuntimeError('No grids in %s' % first)

    root = UsdGeom.Xform.Define(stage, '/' + Tf.MakeValidIdentifier(name))
    if not stage.HasDefaultPrim():
        stage.SetDefaultPrim(root.GetPrim())
    volume = UsdVol.Volume.Define(stage, root.GetPath().AppendChild('volume'))
    for grid in grids:
        field_name = Tf.MakeValidIdentifier(grid)
        field = UsdVol.OpenVDBAsset.Define(stage, volume.GetPath().AppendChild(field_name))
        field.CreateFieldNameAttr(grid)
        attr = field.CreateFilePathAttr(Sdf.AssetPath(first))
        for frame, file in frames.items():
            attr.Set(Sdf.AssetPath(file), frame)
        volume.CreateFieldRelationship(field_name, field.GetPath())

    material = UsdShade.Material.Define(stage, root.GetPath().AppendChild('material'))
    shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild('principled_volume'))
    shader.CreateIdAttr('cycles_principled_volume')
    lower = {g.lower(): g for g in grids}
    density = lower.get('density', grids[0])
    temperature = lower.get('temperature', lower.get('heat', lower.get('flame', '')))
    types = Sdf.ValueTypeNames
    for socket, type, value in (
            ('color', types.Color3f, (0.5, 0.5, 0.5)),
            ('density', types.Float, 1.0),
            ('anisotropy', types.Float, 0.0),
            ('absorption_color', types.Color3f, (0.0, 0.0, 0.0)),
            ('emission_strength', types.Float, 0.0),
            ('emission_color', types.Color3f, (1.0, 1.0, 1.0)),
            ('blackbody_intensity', types.Float, 1.0 if temperature else 0.0),
            ('blackbody_tint', types.Color3f, (1.0, 1.0, 1.0)),
            ('temperature', types.Float, 1000.0),
            ('density_attribute', types.String, Tf.MakeValidIdentifier(density)),
            ('color_attribute', types.String, ''),
            ('temperature_attribute', types.String,
             Tf.MakeValidIdentifier(temperature) if temperature else '')):
        shader.CreateInput(socket, type).Set(value)
    material.CreateOutput('cycles:volume', types.Token).ConnectToSource(
        shader.CreateOutput('volume', types.Token))
    UsdShade.MaterialBindingAPI.Apply(volume.GetPrim()).Bind(material)
    return volume


def create(path, name=None, matrix=None):
    """MayaUSD stage of a .vdb file or sequence; its proxy shape."""
    cmds.loadPlugin('mayaUsdPlugin', quiet=True)
    import mayaUsd.lib
    import mayaUsd_createStageWithNewLayer
    name = name or re.sub(r'[\d#._-]*\.vdb$', '', os.path.basename(path), flags=re.I) or 'volume'
    shape = mayaUsd_createStageWithNewLayer.createStageWithNewLayer()
    transform = '|'.join(shape.split('|')[:-1])
    try:
        author(mayaUsd.lib.GetPrim(shape).GetStage(), path, name)
    except Exception:
        cmds.delete(transform)
        raise
    if matrix:
        cmds.xform(transform, worldSpace=True, matrix=matrix)
    transform = cmds.rename(transform, re.sub(r'[^A-Za-z0-9_]', '_', name) + '_vdb')
    return cmds.listRelatives(transform, shapes=True, fullPath=True)[0]


def import_volume(*_):
    """Cycles menu: stages of the files of the selected aiVolume shapes, else of a .vdb file."""
    volumes = cmds.ls(selection=True, dag=True, type='aiVolume', long=True) or []
    items = [(cmds.getAttr(v + '.filename') or '', cmds.listRelatives(v, parent=True)[0],
              cmds.xform(v.rsplit('|', 1)[0], query=True, worldSpace=True, matrix=True))
             for v in volumes]
    if not items:
        files = cmds.fileDialog2(fileMode=1, caption='OpenVDB Volume', okCaption='Open',
                                 fileFilter='OpenVDB (*.vdb)')
        items = [(files[0], None, None)] if files else []
    shapes = []
    for path, name, matrix in items:
        try:
            shapes.append(create(path, name, matrix))
        except (OSError, RuntimeError, ValueError) as e:
            om.MGlobal.displayError('Cycles: %s' % e)
    if shapes:
        cmds.select(shapes)
    return shapes

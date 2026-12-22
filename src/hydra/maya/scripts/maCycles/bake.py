# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Baking meshes to texture files, like Blender's Cycles bake: Cycles > Bake Textures..., or

    import maCycles.bake
    maCycles.bake.bake('ball', passes=('albedo', 'normal'), path='D:/tex/ball_<Pass>.png',
                       size=(2048, 2048), samples=64)

in Maya, mayapy and batch scripts. A bake is a final render (final_frame.py) of the UV space of the
mesh instead of the camera's view, offscreen: the passes are final AOVs of the delegate (aovs.py),
which converts them (normal space, margin) and writes a texture file each.

The meshes go to the delegate by their DAG paths, which cover every render item of a shape (one per
material). The bake UVs go there too (HdCyclesSetBakeUVs): mayaHydra gives a mesh only the UV
set its viewport shading reads, which is none without textures.
"""

import ctypes
import os
from functools import partial

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import GLOBALS, apply_setting, attr_name, defer, ensure_globals, get_setting, set_setting

WINDOW = 'maCyclesBake'
# Render settings of the delegate. Only bakes set the first five.
OBJECT = 'cycles:bake_object'
SOURCE = 'cycles:bake_source'
CAGE = 'cycles:bake_cage_object'
SELECTED_TO_ACTIVE = 'cycles:bake_use_selected_to_active'
UDIM = 'cycles:bake_udim'
NORMAL_SPACE = 'cycles:bake_normal_space'
SPACES = [('Tangent', 'tangent'), ('Object', 'object'), ('World', 'world')]
AXES = [('+X', 'pos_x'), ('+Y', 'pos_y'), ('+Z', 'pos_z'), ('-X', 'neg_x'), ('-Y', 'neg_y'),
        ('-Z', 'neg_z')]

# (key, label, the delegate's AOV)
PASSES = [('combined', 'Combined', 'combined'), ('albedo', 'Albedo', 'diffuse_color'),
          ('normal', 'Normal', 'normal'), ('ao', 'Ambient Occlusion', 'ao'),
          ('emission', 'Emission', 'emission'), ('roughness', 'Roughness', 'roughness')]
AOVS = {key: aov for key, _, aov in PASSES}
FORMATS = ('png', 'tif', 'exr', 'jpg', 'tga')
BITS = (8, 16, 32)
PASS_TOKEN = '<Pass>'
UDIM_TOKEN = '<UDIM>'


def available():
    return ensure_globals() and cmds.attributeQuery(attr_name(OBJECT), node=GLOBALS, exists=True)


# What to bake

def mesh_shape(node):
    """The long name of the mesh shape of a node, '' without one."""
    shapes = cmds.ls(node, dag=True, type='mesh', noIntermediate=True, long=True)
    return shapes[0] if shapes else ''


def _dag_path(node):
    return om.MSelectionList().add(node).getDagPath(0)


def _prim_path(node):
    from .overrides import prim_path
    return prim_path(_dag_path(node))


def face_corners(shape, uv_set=None):
    """(points, uvs, faces) of the corners of the mesh's faces that have UVs in the set (default:
    the current one), numpy arrays: what the delegate matches its triangles with."""
    import numpy
    mesh = om.MFnMesh(_dag_path(shape))
    uv_set = uv_set or mesh.currentUVSetName()
    if uv_set not in mesh.getUVSetNames():
        raise RuntimeError('Cycles Bake: %s has no UV set %s' % (shape, uv_set))
    if cmds.getAttr(shape + '.displaySmoothMesh'):
        # Smooth mesh preview: Cycles gets the smoothed mesh too.
        data = om.MFnMeshData().create()
        mesh = om.MFnMesh(mesh.generateSmoothMesh(data))
    counts, vertices = (numpy.array(a, numpy.int32) for a in mesh.getVertices())
    uv_counts, uv_ids = (numpy.array(a, numpy.int32) for a in mesh.getAssignedUVs(uv_set))
    us, vs = mesh.getUVs(uv_set)
    points = numpy.array(mesh.getFloatPoints(), numpy.float32).reshape(-1, 4)[:, :3]
    # The corners of faces without UVs have none in uv_ids.
    faces = numpy.repeat(numpy.arange(len(counts), dtype=numpy.int32), counts)
    mapped = uv_counts[faces] > 0
    uvs = numpy.stack([numpy.array(us, numpy.float32), numpy.array(vs, numpy.float32)],
                      axis=1)[uv_ids]
    if not len(uvs):
        raise RuntimeError('Cycles Bake: %s has no UVs in the set %s' % (shape, uv_set))
    return (numpy.ascontiguousarray(points[vertices[mapped]]), numpy.ascontiguousarray(uvs),
            numpy.ascontiguousarray(faces[mapped]))


def udim_tiles(uvs, faces):
    """The UDIM tiles of the faces, from the middle of their UVs."""
    import numpy
    _, index = numpy.unique(faces, return_inverse=True)
    count = numpy.bincount(index)
    u, v = (numpy.floor(numpy.bincount(index, uvs[:, i]) / count).astype(int) for i in (0, 1))
    inside = (u >= 0) & (u < 10) & (v >= 0)
    return [int(t) for t in numpy.unique(1001 + u[inside] + 10 * v[inside])]


def image_files(path, passes, tiles, shape='bake'):
    """{(pass, tile): file}: <Pass> and <UDIM> in the path replaced, added before the extension
    when needed. No path: "<mesh>_<Pass>.png" in the sourceimages folder of the project."""
    root, ext = os.path.splitext(path or '')
    if not path:
        folder = cmds.workspace(expandName=cmds.workspace(fileRuleEntry='sourceImages')
                                or 'sourceimages')
        root, ext = folder + '/' + shape.split('|')[-1].replace(':', '_') + '_' + PASS_TOKEN, '.png'
    if ext.lower().lstrip('.') not in FORMATS + ('tiff', 'jpeg'):
        raise RuntimeError('Cycles Bake: unknown image format "%s" (%s)' % (ext,
                                                                            ', '.join(FORMATS)))
    if len(passes) > 1 and PASS_TOKEN not in root:
        root += '_' + PASS_TOKEN
    if len(tiles) > 1 and UDIM_TOKEN not in root:
        root += '.' + UDIM_TOKEN
    return {(key, tile): (root.replace(PASS_TOKEN, key).replace(UDIM_TOKEN, str(tile)) +
                          ext).replace('\\', '/')
            for key in passes for tile in tiles}


# The bake

def _delegate():
    from . import aovs
    dll = aovs._dll()
    if not dll or not hasattr(dll, 'HdCyclesSetBakeUVs'):
        raise RuntimeError('Cycles Bake: this hdCycles.dll cannot bake to files, update maCycles')
    dll.HdCyclesSetBakeUVs.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_int]
    dll.HdCyclesSetBakeUVs.restype = None
    return dll


def _write(dll, files, passes, tile, bits, signed_normals):
    """The baked passes of a tile to their files."""
    exr = files[passes[0], tile].lower().endswith('.exr')
    bits16 = bits < 32 if exr else bits > 8
    flags = 4 | (1 if bits16 else 0) | (8 if signed_normals else 0)
    folder, name = os.path.split(files[passes[0], tile])
    os.makedirs(folder or '.', exist_ok=True)
    # The delegate names the files by AOV: written next to the textures, then renamed.
    part = '%s/.maCycles_%d_<RenderPass>%s' % (folder or '.', os.getpid(),
                                               os.path.splitext(name)[1])
    count = dll.HdCyclesWriteFinalAovs(part.encode(), flags, b'zip')
    for key in passes:
        baked = part.replace('<RenderPass>', AOVS.get(key, key).replace(':', '_'))
        if count <= 0 or not os.path.exists(baked):
            raise RuntimeError('Cycles Bake: could not write %s' % files[key, tile])
        os.makedirs(os.path.dirname(files[key, tile]) or '.', exist_ok=True)
        os.replace(baked, files[key, tile])
    return [files[key, tile] for key in passes]


def bake(mesh=None, passes=('combined',), path=None, size=(1024, 1024), samples=None, margin=None,
         uv_set=None, udim=1001, sources=(), cage=None, extrusion=None, max_ray_distance=None,
         normal_space=None, bits=8, report=None):
    """Bake a mesh (default: the last selected) to texture files, returns their paths.

    passes: combined, albedo, normal, ao, emission, roughness, or other AOV names of the delegate
    (aovs.py), one file each. path: the file, with <Pass> and <UDIM> (image_files).
    size: width and height, or one number. samples: default the Final Samples. udim: a tile, or
    'all' tiles with UVs. sources: meshes or groups to bake onto the mesh (Selected to Active),
    by rays from the cage mesh, or from the mesh pushed out by the extrusion. margin, extrusion,
    max_ray_distance, normal_space (tangent, object, world): default the scene's settings. bits:
    8, 16 or 32 per channel (OpenEXR: 16 or 32-bit floats, other formats: up to 16); colors are
    sRGB encoded but in OpenEXR. report(sample, samples, fraction) returns True to cancel
    (render.Cancelled)."""
    from . import final_frame, render
    passes = list(dict.fromkeys([passes] if isinstance(passes, str) else passes))
    if not passes:
        raise RuntimeError('Cycles Bake: no passes')
    if bits not in BITS:
        raise RuntimeError('Cycles Bake: bits are 8, 16 or 32')
    if not available():
        raise RuntimeError('Cycles Bake: mayaHydra or this Cycles build cannot bake')
    shape = mesh_shape(mesh or (cmds.ls(selection=True, long=True) or [''])[-1])
    if not shape:
        raise RuntimeError('Cycles Bake: no mesh to bake')
    for node in [shape] + ([cage] if cage else []) + list(sources):
        if not mesh_shape(node):
            raise RuntimeError('Cycles Bake: %s is not a mesh' % node)
        # mayaHydra sends only visible meshes.
        if not cmds.ls(mesh_shape(node), visible=True):
            raise RuntimeError('Cycles Bake: %s is hidden' % node)
    points, uvs, faces = face_corners(shape, uv_set)
    tiles = udim_tiles(uvs, faces) if udim == 'all' else [int(udim)]
    if not tiles:
        raise RuntimeError('Cycles Bake: %s has no UVs in UDIM tiles' % shape)
    files = image_files(path, passes, tiles, shape)
    width, height = (size, size) if isinstance(size, int) else size

    settings = {
        'cycles:integrator:use_denoise': False,
        'cycles:bake_uv_map': '',
        SOURCE: ' '.join(_prim_path(node) for node in sources),
        SELECTED_TO_ACTIVE: bool(sources),
        CAGE: _prim_path(mesh_shape(cage)) if cage else '',
        UDIM: tiles[0],
        OBJECT: _prim_path(shape),
    }
    for key, value in (('cycles:samples', samples), ('cycles:bake_margin', margin),
                       ('cycles:bake_cage_extrusion', extrusion),
                       ('cycles:bake_max_ray_distance', max_ray_distance),
                       (NORMAL_SPACE, normal_space)):
        if value is not None:
            settings[key] = value
    signed_normals = (normal_space or get_setting(NORMAL_SPACE) or 'tangent') != 'tangent'

    batch = cmds.about(batch=True)
    if batch:
        render.batch_environment()
    dll = _delegate()
    render._prepare_scene()
    camera = cmds.listCameras(perspective=True)[0]  # A render needs one, a bake does not use it.
    prefix = '%s.imageFilePrefix' % GLOBALS
    written = []
    dll.HdCyclesSetBakeUVs(points.ctypes.data, uvs.ctypes.data, faces.ctypes.data, len(faces))
    dll.HdCyclesSetFinalAovs(' '.join(AOVS.get(key, key) for key in passes).encode())
    try:
        with final_frame.final_settings(camera, batch=batch, extra=settings):
            old_prefix = cmds.getAttr(prefix)
            # ogsRender writes an image: not over one of the user's.
            cmds.setAttr(prefix, 'maCyclesBake', type='string')
            try:
                for tile in tiles:
                    if tile != tiles[0]:
                        set_setting(UDIM, tile)
                    image = final_frame.render_frame(camera, width, height,
                                                     report or (lambda *_: False),
                                                     noRenderView=True)
                    if image and os.path.exists(image):
                        os.remove(image)
                    written += _write(dll, files, passes, tile, bits, signed_normals)
            finally:
                cmds.setAttr(prefix, old_prefix or '', type='string')
    finally:
        dll.HdCyclesSetFinalAovs(None)
        dll.HdCyclesSetBakeUVs(None, None, None, 0)
    return written


# The window

# The mesh settings of the delegate, controls on their attributes (saved with the scene).
SETTINGS = [
    ('cycles:bake_margin', 'Margin (px)', None),
    ('cycles:bake_cage_extrusion', 'Cage Extrusion', None),
    ('cycles:bake_max_ray_distance', 'Max Ray Distance', None),
    (NORMAL_SPACE, 'Normal Space', SPACES),
    ('cycles:bake_normal_r', 'Swizzle R', AXES),
    ('cycles:bake_normal_g', 'Swizzle G', AXES),
    ('cycles:bake_normal_b', 'Swizzle B', AXES),
]
_DEFAULTS = {'mesh': '', 'sources': [], 'cage': '', 'passes': ['combined'], 'width': 1024,
             'height': 1024, 'samples': 64, 'uv_set': '', 'udim': 1001, 'all_tiles': False,
             'selected_to_active': False, 'path': '', 'bits': 8}
_state = dict(_DEFAULTS)


def _selected_meshes():
    return [n for n in cmds.ls(selection=True, long=True) or [] if mesh_shape(n)]


def use_selection(*_):
    """The last selected mesh is the object to bake, the others the sources (Selected to Active),
    like Blender's active and selected objects."""
    meshes = _selected_meshes()
    if not meshes:
        cmds.warning('Cycles Bake: select a mesh')
        return
    _state.update(mesh=meshes[-1], sources=meshes[:-1], uv_set='',
                  selected_to_active=len(meshes) > 1)
    defer(show)  # It replaces the window, and this button.


def use_cage(*_):
    meshes = _selected_meshes()
    _state['cage'] = meshes[-1] if meshes else ''
    defer(show)


def _set(key, value):
    _state[key] = value


def _toggle_pass(key, on):
    _state['passes'] = [k for k, _, _ in PASSES if (on if k == key else k in _state['passes'])]


def _browse(*_):
    result = cmds.fileDialog2(fileMode=0, caption='Bake to',
                              fileFilter=';;'.join('%s (*.%s)' % (f.upper(), f) for f in FORMATS))
    if result:
        _state['path'] = result[0]
        cmds.textFieldButtonGrp('maCyclesBakePath', edit=True, text=result[0])


def _bake_button(*_):
    from . import render
    state = _state
    if state['selected_to_active'] and not state['sources']:
        cmds.warning('Cycles Bake: Selected to Active needs source meshes')
        return
    s2a = state['selected_to_active']
    with render._progress_bar('Cycles bake') as bar:
        def report(sample, samples, fraction):
            cmds.progressBar(bar, edit=True, progress=int(fraction * 1000),
                             status='Cycles bake: sample %d/%d (Esc stops)' % (sample, samples))
            return cmds.progressBar(bar, query=True, isCancelled=True)

        try:
            files = bake(state['mesh'], state['passes'], state['path'],
                         (state['width'], state['height']), state['samples'],
                         uv_set=state['uv_set'], udim='all' if state['all_tiles'] else state['udim'],
                         sources=state['sources'] if s2a else (),
                         cage=state['cage'] if s2a else None, bits=state['bits'], report=report)
        except render.Cancelled:
            om.MGlobal.displayWarning('Cycles Bake: cancelled')
            return
        except (RuntimeError, OSError) as e:
            om.MGlobal.displayError(str(e))
            return
    om.MGlobal.displayInfo('Cycles Bake: wrote %s' % ', '.join(files))


def _menu(label, items, value, command):
    """An option menu of (label, value) items."""
    menu = cmds.optionMenuGrp(label=label, changeCommand=lambda name: command(dict(items)[name]))
    for name, _ in items:
        cmds.menuItem(label=name)
    values = [v for _, v in items]
    if value in values:
        cmds.optionMenuGrp(menu, edit=True, select=values.index(value) + 1)


def show(*_):
    if not available():
        cmds.warning('Cycles Bake: this Cycles build has no bake settings')
        return
    if not _state['mesh'] or not cmds.objExists(_state['mesh']):
        meshes = _selected_meshes()
        _state.update(mesh=meshes[-1] if meshes else '', sources=meshes[:-1],
                      selected_to_active=len(meshes) > 1, uv_set='')
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    cmds.window(WINDOW, title='Cycles Bake', width=460)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=4, columnAttach=('both', 6))

    def short(nodes):
        return ', '.join(n.split('|')[-1] for n in nodes)

    cmds.textFieldGrp(label='Mesh', editable=False, text=short([_state['mesh']]))
    cmds.button(label='Use Selection (last selected = mesh to bake, others = sources)',
                command=use_selection)

    cmds.text(label='Passes', align='left', font='boldLabelFont')
    cmds.rowColumnLayout(numberOfColumns=3, columnWidth=[(1, 150), (2, 150), (3, 150)])
    for key, label, _ in PASSES:
        cmds.checkBox(label=label, value=key in _state['passes'],
                      changeCommand=partial(_toggle_pass, key))
    cmds.setParent('..')

    cmds.text(label='Image', align='left', font='boldLabelFont')
    cmds.intFieldGrp(label='Resolution', numberOfFields=2, value1=_state['width'],
                     value2=_state['height'],
                     changeCommand=lambda w, h: _state.update(width=max(1, int(w)),
                                                              height=max(1, int(h))))
    cmds.intFieldGrp(label='Samples', value1=_state['samples'],
                     changeCommand=lambda n: _set('samples', max(1, int(n))))
    shape = mesh_shape(_state['mesh']) if _state['mesh'] else ''
    sets = cmds.polyUVSet(shape, query=True, allUVSets=True) or [] if shape else []
    current = (cmds.polyUVSet(shape, query=True, currentUVSet=True) or [''])[0] if sets else ''
    _menu('UV Set', [(s, s) for s in dict.fromkeys(sets)] or [('(no UVs)', '')],
          _state['uv_set'] or current, partial(_set, 'uv_set'))
    cmds.intFieldGrp('maCyclesBakeUdim', label='UDIM Tile', value1=_state['udim'],
                     enable=not _state['all_tiles'],
                     changeCommand=lambda n: _set('udim', max(1001, int(n))))

    def all_tiles(on):
        _set('all_tiles', on)
        cmds.intFieldGrp('maCyclesBakeUdim', edit=True, enable=not on)
    cmds.checkBoxGrp(label='', label1='All UDIM Tiles with UVs', value1=_state['all_tiles'],
                     changeCommand=all_tiles)
    cmds.textFieldButtonGrp('maCyclesBakePath', label='File', buttonLabel='...',
                            text=_state['path'], buttonCommand=_browse,
                            changeCommand=partial(_set, 'path'),
                            placeholderText='sourceimages/<mesh>_<Pass>.png')
    _menu('Bits per Channel', [(str(b), b) for b in BITS], _state['bits'], partial(_set, 'bits'))
    cmds.text(label='PNG, TIFF, OpenEXR, JPEG or TGA by the file extension, one file per pass: '
                    '<Pass> and <UDIM> in the name are replaced.', align='left', wordWrap=True)

    cmds.text(label='Selected to Active', align='left', font='boldLabelFont')
    cmds.checkBoxGrp(label='', label1='Bake the sources onto the mesh',
                     value1=_state['selected_to_active'],
                     changeCommand=partial(_set, 'selected_to_active'))
    cmds.textFieldGrp(label='Sources', editable=False, text=short(_state['sources']))
    cmds.textFieldGrp(label='Cage', editable=False, text=short([_state['cage']]))
    cmds.button(label='Use Selected as Cage (nothing selected: none)', command=use_cage)

    cmds.text(label='Settings (saved with the scene)', align='left', font='boldLabelFont')
    for key, label, items in SETTINGS:
        if not cmds.attributeQuery(attr_name(key), node=GLOBALS, exists=True):
            continue
        if items:
            _menu(label, items, get_setting(key), partial(set_setting, key))
        else:
            cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, attr_name(key)), label=label,
                                changeCommand=partial(apply_setting, key))
    cmds.button(label='Bake', height=32, command=_bake_button)
    cmds.showWindow(WINDOW)


def reset(*_):
    """A new scene: its meshes are others, and it renders the camera (scenes saved with a bake
    object of the former bake preview)."""
    _state.update(mesh='', sources=[], cage='', uv_set='')
    if available() and get_setting(OBJECT):
        set_setting(OBJECT, '')

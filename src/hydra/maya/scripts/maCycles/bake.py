# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles bake settings: the delegate renders the UV space of a mesh instead of the camera.

The bake render settings name meshes by their prim path in mayaHydra's render index (render items
of the mesh shape), which this window finds for the selected Maya meshes. Preview in Viewport
bakes in the Cycles viewports: they show the UV space of the object while it is on.

Not in the Cycles menu yet (maCycles.bake.show() opens it): with a bake object set, mayaHydra's
viewport shows no Cycles image (interactive and final-frame delegate paths), and baking to files
needs the final render path.
"""

from functools import partial

import maya.cmds as cmds
import maya.mel as mel

from . import GLOBALS, RENDERER, attr_name, ensure_globals, get_setting, set_setting

WINDOW = 'maCyclesBake'
OBJECT = 'cycles:bake_object'
SOURCE = 'cycles:bake_source'
SELECTED_TO_ACTIVE = 'cycles:bake_use_selected_to_active'
CAGE = 'cycles:bake_cage_object'
SPACES = [('Tangent', 'tangent'), ('Object', 'object'), ('World', 'world')]
AXES = [('+X', 'pos_x'), ('+Y', 'pos_y'), ('+Z', 'pos_z'), ('-X', 'neg_x'), ('-Y', 'neg_y'),
        ('-Z', 'neg_z')]

SETTINGS = [
    ('cycles:bake_uv_map', 'UV Map', None),
    ('cycles:bake_udim', 'UDIM Tile', None),
    ('cycles:bake_margin', 'Margin (px)', None),
    (SELECTED_TO_ACTIVE, 'Selected to Active', None),
    ('cycles:bake_cage_extrusion', 'Cage Extrusion', None),
    ('cycles:bake_max_ray_distance', 'Max Ray Distance', None),
    ('cycles:bake_normal_space', 'Normal Space', SPACES),
    ('cycles:bake_normal_r', 'Swizzle R', AXES),
    ('cycles:bake_normal_g', 'Swizzle G', AXES),
    ('cycles:bake_normal_b', 'Swizzle B', AXES),
]

_state = {'object': '', 'source': [], 'cage': ''}


def available():
    return ensure_globals() and cmds.attributeQuery(attr_name(OBJECT), node=GLOBALS, exists=True)


def prim_path(node):
    """Prim path of a Maya mesh in mayaHydra's render index, '' when it is not rendered.
    shortcut: the first render item of the shape (one per shading group): meshes with several
    materials bake one of them; find the item per face set if that matters."""
    shapes = cmds.ls(node, dag=True, type='mesh', noIntermediate=True, long=True)
    if not shapes:
        return ''
    try:
        prims = mel.eval('mayaHydra -listRenderIndex -r "%s"' % RENDERER) or []
    except RuntimeError:
        return ''
    prefix = '/rprims' + shapes[0].replace('|', '/') + '/'
    items = sorted(p for p in prims if prefix in p)
    return items[0] if items else ''


def use_selection(*_):
    """The last selected mesh is the object to bake, the others the sources (Selected to Active),
    like Blender's active and selected objects."""
    meshes = [n for n in cmds.ls(selection=True, long=True)
              if cmds.ls(n, dag=True, type='mesh', noIntermediate=True)]
    if not meshes:
        cmds.warning('Cycles Bake: select a mesh')
        return
    _state['object'] = meshes[-1]
    _state['source'] = meshes[:-1]
    _update_ui()
    if _preview_on():
        preview(True)


def use_cage(*_):
    meshes = [n for n in cmds.ls(selection=True, long=True)
              if cmds.ls(n, dag=True, type='mesh', noIntermediate=True)]
    _state['cage'] = meshes[-1] if meshes else ''
    _update_ui()


def _paths():
    """(object, sources, cage) prim paths: '' or missing when a mesh is not rendered."""
    source = [p for p in (prim_path(n) for n in _state['source']) if p]
    return prim_path(_state['object']), ','.join(source), prim_path(_state['cage'])


def preview(on):
    """Bake in the Cycles viewports (on) or render the camera again (off)."""
    if not available():
        return
    if not on:
        set_setting(OBJECT, '')
        return
    obj, source, cage = _paths()
    if not obj:
        cmds.warning('Cycles Bake: %s is not in a Cycles viewport (render a viewport with Cycles '
                     'first)' % (_state['object'] or 'no object'))
        if cmds.checkBox('maCyclesBakePreview', exists=True):
            cmds.checkBox('maCyclesBakePreview', edit=True, value=False)
        return
    set_setting(SOURCE, source)
    set_setting(CAGE, cage)
    set_setting(OBJECT, obj)


def _preview_on():
    return cmds.checkBox('maCyclesBakePreview', exists=True) and \
        cmds.checkBox('maCyclesBakePreview', query=True, value=True)


def _update_ui():
    if not cmds.window(WINDOW, exists=True):
        return
    cmds.textFieldGrp('maCyclesBakeObject', edit=True, text=_state['object'].split('|')[-1])
    cmds.textFieldGrp('maCyclesBakeSource', edit=True,
                      text=', '.join(n.split('|')[-1] for n in _state['source']))
    cmds.textFieldGrp('maCyclesBakeCage', edit=True, text=_state['cage'].split('|')[-1])


def _set_item(key, items, label):
    set_setting(key, dict(items)[label])


def _control(key, label, items):
    if items:
        menu = cmds.optionMenuGrp(label=label, changeCommand=partial(_set_item, key, items))
        for name, _ in items:
            cmds.menuItem(label=name)
        values = [v for _, v in items]
        value = get_setting(key)
        if value in values:
            cmds.optionMenuGrp(menu, edit=True, select=values.index(value) + 1)
        return
    from . import apply_setting
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, attr_name(key)), label=label,
                        changeCommand=partial(apply_setting, key))


def show(*_):
    if not available():
        cmds.warning('Cycles Bake: this Cycles build has no bake settings')
        return
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    cmds.window(WINDOW, title='Cycles Bake', width=420)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=4, columnAttach=('both', 6))
    cmds.text(label='Bakes the UV space of the object: every pass of the render (combined in the '
                    'viewport).', align='left', wordWrap=True)
    cmds.textFieldGrp('maCyclesBakeObject', label='Object', editable=False)
    cmds.textFieldGrp('maCyclesBakeSource', label='Selected (sources)', editable=False)
    cmds.button(label='Use Selection (last selected = object)', command=use_selection)
    cmds.textFieldGrp('maCyclesBakeCage', label='Cage', editable=False)
    cmds.button(label='Use Selected as Cage', command=use_cage)
    for key, label, items in SETTINGS:
        if cmds.attributeQuery(attr_name(key), node=GLOBALS, exists=True):
            _control(key, label, items)
    cmds.checkBox('maCyclesBakePreview', label='Preview in Viewport',
                  value=bool(get_setting(OBJECT)), changeCommand=preview)
    cmds.text(label='Baking to image files comes with final renders (Render View).',
              align='left')
    _update_ui()
    cmds.showWindow(WINDOW)


def reset(*_):
    """A new scene renders the camera: render index paths of the old one mean nothing."""
    _state.update(object='', source=[], cage='')
    if available() and get_setting(OBJECT):
        set_setting(OBJECT, '')

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles render settings window and Cycles menu.

The controls edit mayaHydra's render setting attributes of defaultRenderGlobals, which mayaHydra
sends to the render delegate. The device is a user preference (optionVar): Cycles reads it from
CYCLES_DEVICE when a viewport starts rendering.
"""

import os
from functools import partial

import maya.cmds as cmds
import maya.mel as mel

from . import GLOBALS, RENDERER, attr_name, apply_setting, ensure_globals, restart_viewports, \
    set_setting

WINDOW = 'maCyclesRenderSettings'
MENU = 'maCyclesMenu'
DEVICE_VAR = 'maCyclesDevice'
DEVICES = [('Automatic (best GPU)', 'AUTO'), ('OptiX', 'OPTIX'), ('CUDA', 'CUDA'), ('CPU', 'CPU')]
WORLD_TYPES = [('Default', 'default'), ('Color', 'color'), ('Sky', 'sky'), ('Texture', 'texture')]
# Cycles' DenoiserType values
DENOISERS = [('OpenImageDenoise', 4), ('OptiX', 2), ('DLSS', 8)]

SECTIONS = [
    ('Sampling', [
        ('cycles:samples', 'Samples'),
        ('cycles:time_limit', 'Time Limit (s)'),
        ('cycles:integrator:use_adaptive_sampling', 'Adaptive Sampling'),
        ('cycles:integrator:adaptive_threshold', 'Noise Threshold'),
        ('cycles:integrator:adaptive_min_samples', 'Min Samples'),
        ('cycles:integrator:use_denoise', 'Denoise'),
        ('cycles:integrator:denoiser_type', 'Denoiser', DENOISERS),
        ('cycles:integrator:denoise_start_sample', 'Denoise Start Sample'),
        ('cycles:integrator:seed', 'Seed'),
    ]),
    ('Light Paths', [
        ('cycles:integrator:max_bounce', 'Total Bounces'),
        ('cycles:integrator:max_diffuse_bounce', 'Diffuse'),
        ('cycles:integrator:max_glossy_bounce', 'Glossy'),
        ('cycles:integrator:max_transmission_bounce', 'Transmission'),
        ('cycles:integrator:max_volume_bounce', 'Volume'),
        ('cycles:integrator:transparent_max_bounce', 'Transparent'),
        ('cycles:integrator:sample_clamp_direct', 'Clamp Direct'),
        ('cycles:integrator:sample_clamp_indirect', 'Clamp Indirect'),
        ('cycles:integrator:filter_glossy', 'Filter Glossy'),
        ('cycles:integrator:caustics_reflective', 'Reflective Caustics'),
        ('cycles:integrator:caustics_refractive', 'Refractive Caustics'),
    ]),
    ('Lights', [
        ('cycles:integrator:use_light_tree', 'Light Tree'),
        ('cycles:integrator:light_sampling_threshold', 'Light Threshold'),
    ]),
    ('Film', [
        ('cycles:film:exposure', 'Exposure'),
        ('cycles:film:filter_width', 'Pixel Filter Width'),
        ('cycles:background:transparent', 'Transparent Background'),
    ]),
]

WORLD = [
    ('cycles:world:color', 'Color', ('color', 'texture')),
    ('cycles:world:strength', 'Strength', ('color', 'sky', 'texture')),
    ('cycles:world:rotation', 'Rotation', ('sky', 'texture')),
    ('cycles:world:sun_elevation', 'Sun Elevation', ('sky',)),
    ('cycles:world:sun_rotation', 'Sun Rotation', ('sky',)),
    ('cycles:world:sun_disc', 'Sun Disc', ('sky',)),
    ('cycles:world:sun_size', 'Sun Size', ('sky',)),
    ('cycles:world:sun_intensity', 'Sun Intensity', ('sky',)),
    ('cycles:world:altitude', 'Altitude (m)', ('sky',)),
    ('cycles:world:air', 'Air', ('sky',)),
    ('cycles:world:aerosol', 'Aerosol', ('sky',)),
    ('cycles:world:ozone', 'Ozone', ('sky',)),
]

_jobs = []


# Device

def device():
    return cmds.optionVar(query=DEVICE_VAR) if cmds.optionVar(exists=DEVICE_VAR) else 'AUTO'


def apply_device():
    """Cycles picks the device from CYCLES_DEVICE when a viewport starts rendering. Batch renders
    keep the environment's (Render -device)."""
    if cmds.about(batch=True):
        return
    value = device()
    if value == 'AUTO':
        os.environ.pop('CYCLES_DEVICE', None)
    else:
        os.environ['CYCLES_DEVICE'] = value


def set_device(value):
    cmds.optionVar(stringValue=(DEVICE_VAR, value))
    apply_device()
    restart_viewports()


# Scene

def sync_scene(*_):
    """Settings that follow the Maya scene."""
    if not ensure_globals():
        return
    z_up = cmds.upAxis(query=True, axis=True) == 'z'
    if bool(cmds.getAttr('%s.%s' % (GLOBALS, attr_name('cycles:world:z_up')))) != z_up:
        set_setting('cycles:world:z_up', z_up)


# Window

def _plug(key):
    return '%s.%s' % (GLOBALS, attr_name(key))


def _control(key, label, items=None):
    if items:
        menu = cmds.optionMenuGrp(label=label, changeCommand=partial(_set_item, key, items))
        for name, _ in items:
            cmds.menuItem(label=name)
        value = cmds.getAttr(_plug(key))
        values = [v for _, v in items]
        if value in values:
            cmds.optionMenuGrp(menu, edit=True, select=values.index(value) + 1)
        return menu
    return cmds.attrControlGrp(attribute=_plug(key), label=label,
                               changeCommand=partial(apply_setting, key))


def _set_item(key, items, label):
    value = dict(items)[label]
    set_setting(key, value)
    if key == 'cycles:world:type':
        _update_world_controls()


def _browse_texture(*_):
    files = cmds.fileDialog2(fileMode=1, caption='Environment Texture',
                             fileFilter='Images (*.hdr *.exr *.tx *.tif *.tiff *.png *.jpg);;'
                                        'All Files (*.*)')
    if files:
        cmds.textFieldButtonGrp('maCyclesWorldTexture', edit=True, text=files[0])
        set_setting('cycles:world:texture', files[0])


def _world_type():
    return cmds.getAttr(_plug('cycles:world:type')) or 'default'


def _update_world_controls():
    world = _world_type()
    for control, types in _world_controls:
        if cmds.control(control, exists=True) or cmds.layout(control, exists=True):
            cmds.control(control, edit=True, enable=world in types)
    if cmds.control('maCyclesWorldTexture', exists=True):
        cmds.control('maCyclesWorldTexture', edit=True, enable=world == 'texture')


_world_controls = []


def show(*_):
    """Open the Cycles render settings window."""
    if not ensure_globals():
        cmds.warning('Cycles: mayaHydra is not loaded')
        return
    sync_scene()
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    cmds.window(WINDOW, title='Cycles Render Settings', width=430)
    cmds.scrollLayout(childResizable=True)
    cmds.columnLayout(adjustableColumn=True)
    build_controls()
    cmds.showWindow(WINDOW)


def build_controls():
    """The settings, in the current layout (window or Render Settings tab)."""
    from . import render
    render.ensure_final_globals()
    cmds.frameLayout(label='Final Render', collapsable=True, marginWidth=6, marginHeight=4)
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, render.SAMPLES), label='Samples')
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, render.DENOISE), label='Denoise')
    cmds.text(label='Render View, Render Sequence and batch renders (Render -r cycles). The '
                    'Sampling section is the viewport.', align='left', wordWrap=True)
    cmds.setParent('..')

    cmds.frameLayout(label='Device', collapsable=True, marginWidth=6, marginHeight=4)
    menu = cmds.optionMenuGrp(label='Device',
                              changeCommand=lambda label: set_device(dict(DEVICES)[label]))
    for name, _ in DEVICES:
        cmds.menuItem(label=name)
    values = [v for _, v in DEVICES]
    if device() in values:
        cmds.optionMenuGrp(menu, edit=True, select=values.index(device()) + 1)
    cmds.text(label='Viewports restart rendering when the device changes.', align='left')
    cmds.button(label='Restart Viewport Render', command=lambda *_: restart_viewports())
    cmds.setParent('..')

    for section, controls in SECTIONS:
        cmds.frameLayout(label=section, collapsable=True, marginWidth=6, marginHeight=4)
        for control in controls:
            _control(*control)
        cmds.setParent('..')

    cmds.frameLayout(label='World', collapsable=True, marginWidth=6, marginHeight=4)
    cmds.text(label='Used without a dome light (aiSkyDomeLight or a USD dome light).',
              align='left')
    _control('cycles:world:type', 'Type', WORLD_TYPES)
    cmds.textFieldButtonGrp('maCyclesWorldTexture', label='Texture', buttonLabel='...',
                            text=cmds.getAttr(_plug('cycles:world:texture')) or '',
                            buttonCommand=_browse_texture,
                            changeCommand=lambda text: set_setting('cycles:world:texture', text))
    del _world_controls[:]
    for key, label, types in WORLD:
        _world_controls.append((_control(key, label), types))
    _update_world_controls()
    cmds.setParent('..')


def create_tab():
    """The Cycles tab of Maya's Render Settings window (renderer "cycles")."""
    if not ensure_globals():
        cmds.text(label='Cycles: mayaHydra is not loaded')
        return
    sync_scene()
    cmds.columnLayout('maCyclesGlobalsTab', adjustableColumn=True)
    build_controls()
    cmds.setParent('..')


# Menu

def _build_menu():
    if cmds.about(batch=True):
        return
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)
    main = mel.eval('$tmp = $gMainWindow')
    cmds.menu(MENU, label='Cycles', parent=main, tearOff=True)
    cmds.menuItem(label='Render Settings...', command=show)
    from . import render
    cmds.menuItem(label='Render Current Frame', command=lambda *_: render.render_view(),
                  annotation='Final render of the current frame into the Render View')
    cmds.menuItem(label='Render Sequence', command=render.render_sequence,
                  annotation='Final render of the frame range of the render settings to image '
                             'files')
    cmds.menuItem(divider=True)
    cmds.menuItem(label='Render Viewport with Cycles', command=_render_viewport)
    cmds.menuItem(label='Restart Viewport Render', command=lambda *_: restart_viewports())
    cmds.menuItem(divider=True)
    from . import materials
    cmds.menuItem(label='Translate Maya Materials', checkBox=materials.enabled(),
                  annotation='Send Maya shading networks to Cycles as MaterialX (off: '
                             "mayaHydra's UsdPreviewSurface translation)",
                  command=lambda value: materials.set_enabled(value))
    cmds.menuItem(label='Update Materials', command=lambda *_: materials.sync_all())


def _render_viewport(*_):
    panel = cmds.getPanel(withFocus=True)
    if cmds.getPanel(typeOf=panel) != 'modelPanel':
        panel = cmds.getPanel(visiblePanels=True)
        panel = [p for p in panel if cmds.getPanel(typeOf=p) == 'modelPanel']
        if not panel:
            return
        panel = panel[0]
    from . import OVERRIDE
    cmds.modelEditor(panel, edit=True, rendererOverrideName=OVERRIDE)


def startup():
    apply_device()
    # The option box of the viewport Renderer menu entry opens this window instead of mayaHydra's
    # list of every setting.
    mel.eval('global proc %sOptionBox() '
             '{ python("import maCycles.settings; maCycles.settings.show()"); }'
             % ('mayaHydraRenderOverride_' + RENDERER))
    _build_menu()
    sync_scene()
    for event in ('SceneOpened', 'NewSceneOpened'):
        _jobs.append(cmds.scriptJob(event=(event, sync_scene)))


def shutdown():
    for job in _jobs:
        if cmds.scriptJob(exists=job):
            cmds.scriptJob(kill=job, force=True)
    del _jobs[:]
    for ui in (MENU, WINDOW):
        if cmds.menu(ui, exists=True):
            cmds.deleteUI(ui)
        elif cmds.window(ui, exists=True):
            cmds.deleteUI(ui)

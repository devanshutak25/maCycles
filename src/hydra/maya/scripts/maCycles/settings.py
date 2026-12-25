# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles render settings window and Cycles menu.

The controls edit mayaHydra's render setting attributes of defaultRenderGlobals, which mayaHydra
sends to the render delegate. The device is a user preference (optionVar): Cycles reads it from
CYCLES_DEVICE when a viewport starts rendering. Without a saved preference the user's own
CYCLES_DEVICE applies.
"""

import os
from functools import partial

import maya.OpenMaya
import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel

from . import GLOBALS, RENDERER, attr_name, apply_setting, changed_settings, delegate, \
    ensure_globals, keep_unmodified, restart_viewports, set_setting, setting_scope
from .watcher import Watcher

WINDOW = 'maCyclesRenderSettings'
MENU = 'maCyclesMenu'
DEVICE_VAR = 'maCyclesDevice'
DEVICES = [('Automatic (best GPU)', 'AUTO'), ('OptiX', 'OPTIX'), ('CUDA', 'CUDA'), ('CPU', 'CPU')]
WORLD_TYPES = [('Default', 'default'), ('Color', 'color'), ('Sky', 'sky'), ('Texture', 'texture')]
# Cycles' DenoiserType values
DENOISERS = [('OpenImageDenoise', 4), ('OptiX', 2), ('DLSS', 8)]

PATTERNS = [('Automatic', 'automatic'), ('Classic (Tabulated Sobol)', 'tabulated_sobol'),
            ('Sobol-Burley', 'sobol_burley'), ('Blue-Noise (pure)', 'blue_noise_pure'),
            ('Blue-Noise (round)', 'blue_noise_round'), ('Blue-Noise (first)', 'blue_noise_first')]
PASSES = [('None', 'none'), ('Albedo', 'albedo'), ('Albedo and Normal', 'albedo_normal')]
PREFILTERS = [('None', 'none'), ('Fast', 'fast'), ('Accurate', 'accurate')]
QUALITIES = [('High', 'high'), ('Balanced', 'balanced'), ('Fast', 'fast')]
UPSCALES = [('None', 'none'), ('Quality', 'quality'), ('Balanced', 'balanced'),
            ('Performance', 'performance'), ('Ultra Performance', 'ultra_performance')]
PIXEL_SIZES = [('1x', '1'), ('2x', '2'), ('4x', '4'), ('8x', '8')]
TEXTURE_LIMITS = [('No Limit', 'off')] + [(s, s) for s in
                                          ('128', '256', '512', '1024', '2048', '4096', '8192')]
CURVE_SHAPES = [('Rounded Ribbons', 'ribbon'), ('3D Curves', 'thick')]
FAST_GI = [('Replace', 'replace'), ('Add', 'add')]
OVERRIDES = [('None', ''), ('Clay', 'clay')]
FAKE_CAUSTICS = [('Off', 'off'), ('Karma Properties Only', 'karma'), ('On', 'on')]
OUTLINE_MODES = [('Determined', 'determined'), ('Random', 'random')]
LIGHTING_OVERRIDES = [('Off', 'off'), ('Emissive Objects', 'emissive'),
                      ('Headlight', 'headlight'), ('Dome Light', 'dome')]
# Houdini's viewport lighting modes, which the delegate reads
SCENE_LIGHTS, STUDIO_LIGHT = 5, 2
VIEWPORT_LIGHTING = [('Scene Lights', SCENE_LIGHTS), ('Studio Light', STUDIO_LIGHT),
                     ('Headlight', 1), ('No Lights', 0)]
STUDIO_LIGHTS = [(s.title(), s) for s in ('city', 'courtyard', 'forest', 'interior', 'night',
                                          'studio', 'sunrise', 'sunset', 'file', 'white')]
# Cycles' DenoiserPrefilter, DenoiserQuality and FilterType values
FINAL_PREFILTERS = [('None', 1), ('Fast', 2), ('Accurate', 3)]
FINAL_QUALITIES = [('High', 1), ('Balanced', 2), ('Fast', 3)]
PIXEL_FILTERS = [('Box', 0), ('Gaussian', 1), ('Blackman-Harris', 2)]
PANORAMAS = [('None', 'none'), ('Equirectangular', 'equirectangular'),
             ('Equiangular Cubemap Face', 'equiangular_cubemap_face'),
             ('Mirror Ball', 'mirrorball'), ('Fisheye Equidistant', 'fisheye_equidistant'),
             ('Fisheye Equisolid', 'fisheye_equisolid'),
             ('Central Cylindrical', 'panorama_central_cylindrical')]
OIDN, DLSS = 4, 8

# The delegate's session settings (IsSessionSetting): they apply to a new render, so the Cycles
# viewports restart when one changes.
SESSION = {
    'cycles:use_cpu_too', 'cycles:gpu_devices', 'cycles:threads', 'cycles:shading_system',
    'cycles:tile_size',
    'cycles:pixel_size', 'cycles:use_resolution_divider', 'cycles:use_spatial_splits',
    'cycles:use_compact_bvh', 'cycles:bvh_time_steps', 'cycles:use_curves_bvh',
    'cycles:curve_shape', 'cycles:curve_subdivisions', 'cycles:use_texture_cache',
    'cycles:auto_texture_cache', 'cycles:texture_cache_path', 'cycles:texture_limit',
    'cycles:use_simplify', 'cycles:texture_resolution', 'cycles:texture_resolution_render',
}


def C(key, label, items=None, when=(), help=None):
    """A control: a setting with a menu of (label, value) items or an attribute control, enabled
    while each (key, value) of when holds."""
    return {'key': key, 'label': label, 'items': items, 'when': when, 'help': help}


DEVICE_SETTINGS = [
    C('cycles:gpu_devices', 'GPU Devices',
      help='GPUs to render with: indices from 0 (0,2) or parts of their names (RTX 4090). '
           'Empty for all of them.'),
    C('cycles:shading_system', 'Open Shading Language',
      help='Shaders run as OSL, which the Cycles Script node needs. CPU and OptiX only, slower. '
           'Restarts the render.'),
    C('cycles:use_cpu_too', 'Use CPU Too',
      help='Final renders also render on the CPU; the viewport uses the GPUs only.'),
]


# Panels like Blender's Cycles render properties: (label, controls and sub-panels).
SECTIONS = [
    ('Sampling', [
        C('cycles:samples', 'Samples'),
        C('cycles:time_limit', 'Time Limit (s)'),
        C('cycles:integrator:use_adaptive_sampling', 'Adaptive Sampling',
          help='Final renders: the viewport uses Viewport Noise Threshold.'),
        C('cycles:integrator:adaptive_threshold', 'Noise Threshold',
          when=(('cycles:integrator:use_adaptive_sampling', True),)),
        C('cycles:integrator:adaptive_min_samples', 'Min Samples',
          when=(('cycles:integrator:use_adaptive_sampling', True),)),
        ('Viewport', [
            C('cycles:use_preview_adaptive_sampling', 'Viewport Noise Threshold'),
            C('cycles:preview_adaptive_threshold', 'Threshold',
              when=(('cycles:use_preview_adaptive_sampling', True),)),
            C('cycles:preview_adaptive_min_samples', 'Min Samples',
              when=(('cycles:use_preview_adaptive_sampling', True),)),
        ]),
        ('Denoise', [
            C('cycles:integrator:use_denoise', 'Denoise'),
            C('cycles:integrator:denoiser_type', 'Denoiser', DENOISERS,
              help='DLSS denoises the viewport (RTX GPU, driver 620 or newer); final renders use '
                   'OpenImageDenoise instead.'),
            C('cycles:integrator:denoise_start_sample', 'Start Sample'),
            C('cycles:integrator:denoise_use_gpu', 'Use GPU',
              when=(('cycles:integrator:denoiser_type', OIDN),)),
            C('cycles:denoising_input_passes', 'Passes', PASSES, help='Final renders.'),
            C('cycles:integrator:denoiser_prefilter', 'Prefilter', FINAL_PREFILTERS,
              when=(('cycles:integrator:denoiser_type', OIDN),), help='Final renders.'),
            C('cycles:integrator:denoiser_quality', 'Quality', FINAL_QUALITIES,
              when=(('cycles:integrator:denoiser_type', OIDN),), help='Final renders.'),
            C('cycles:preview_denoising_input_passes', 'Viewport Passes', PASSES),
            C('cycles:preview_denoising_prefilter', 'Viewport Prefilter', PREFILTERS,
              when=(('cycles:integrator:denoiser_type', OIDN),)),
            C('cycles:preview_denoising_quality', 'Viewport Quality', QUALITIES,
              when=(('cycles:integrator:denoiser_type', OIDN),)),
            C('cycles:preview_denoising_upscale_quality', 'Viewport Upscale', UPSCALES,
              when=(('cycles:integrator:denoiser_type', DLSS),),
              help='DLSS renders the viewport at a lower resolution and upscales it.'),
        ]),
        ('Path Guiding', [
            C('cycles:integrator:use_guiding', 'Path Guiding',
              help='Learns where light comes from, for caustics and indirect light. CPU only.'),
            C('cycles:integrator:guiding_training_samples', 'Training Samples',
              when=(('cycles:integrator:use_guiding', True),)),
            C('cycles:integrator:use_surface_guiding', 'Surface',
              when=(('cycles:integrator:use_guiding', True),)),
            C('cycles:integrator:use_volume_guiding', 'Volume',
              when=(('cycles:integrator:use_guiding', True),)),
        ]),
        ('Advanced', [
            C('cycles:integrator:sampling_pattern', 'Pattern', PATTERNS),
            C('cycles:integrator:seed', 'Seed'),
            C('cycles:use_animated_seed', 'Animated Seed',
              help='A different noise pattern on every frame.'),
            C('cycles:auto_scrambling_distance', 'Automatic Scrambling Distance',
              when=(('cycles:integrator:sampling_pattern', 'tabulated_sobol'),)),
            C('cycles:preview_scrambling_distance', 'Viewport Scrambling',
              when=(('cycles:integrator:sampling_pattern', 'tabulated_sobol'),)),
            C('cycles:integrator:scrambling_distance', 'Scrambling Distance',
              when=(('cycles:integrator:sampling_pattern', 'tabulated_sobol'),)),
            C('cycles:integrator:min_bounce', 'Min Light Bounces'),
            C('cycles:integrator:transparent_min_bounce', 'Min Transparent Bounces'),
            C('cycles:integrator:use_gsplat_peeling', 'Depth Peel Gaussian Splats',
              help='Gaussian splats of USD stages in depth order, noise free.'),
        ]),
    ]),
    ('Light Paths', [
        C('cycles:integrator:max_bounce', 'Total Bounces'),
        C('cycles:integrator:max_diffuse_bounce', 'Diffuse'),
        C('cycles:integrator:max_glossy_bounce', 'Glossy'),
        C('cycles:integrator:max_transmission_bounce', 'Transmission'),
        C('cycles:integrator:max_volume_bounce', 'Volume'),
        C('cycles:integrator:transparent_max_bounce', 'Transparent'),
        C('cycles:integrator:thin_wall_at_transmission_limit', 'Thin Wall at Transmission Limit',
          help='Glass past the transmission limit lets light straight through, instead of '
               'rendering black.'),
        C('cycles:integrator:sample_clamp_direct', 'Clamp Direct'),
        C('cycles:integrator:sample_clamp_indirect', 'Clamp Indirect'),
        C('cycles:integrator:filter_glossy', 'Filter Glossy'),
        C('cycles:integrator:caustics_reflective', 'Reflective Caustics'),
        C('cycles:integrator:caustics_refractive', 'Refractive Caustics'),
        C('cycles:fake_caustics', 'Fake Caustics', FAKE_CAUSTICS,
          help='On: tinted see-through shadows of glass and water, without the noise of '
               'refractive caustics. Karma Properties Only: for materials and objects of USD '
               'stages that ask for them.'),
        C('cycles:integrator:dielectric_default_priority', 'Dielectric Priority',
          help='Nested dielectric priority of all objects (glass in water, ice in a drink).'),
        ('Fast GI Approximation', [
            C('cycles:fast_gi', 'Fast GI Approximation'),
            C('cycles:fast_gi_method', 'Method', FAST_GI, when=(('cycles:fast_gi', True),)),
            C('cycles:ao_bounces', 'Bounces',
              when=(('cycles:fast_gi', True), ('cycles:fast_gi_method', 'replace'))),
            C('cycles:ao_factor', 'AO Factor', when=(('cycles:fast_gi', True),)),
            C('cycles:integrator:ao_distance', 'AO Distance', when=(('cycles:fast_gi', True),)),
        ]),
    ]),
    ('Lights', [
        C('cycles:integrator:use_light_tree', 'Light Tree'),
        C('cycles:integrator:light_sampling_threshold', 'Light Threshold',
          when=(('cycles:integrator:use_light_tree', False),)),
    ]),
    ('Volumes', [
        C('cycles:integrator:volume_ray_marching', 'Biased',
          help='Ray marching in steps instead of the unbiased method.'),
        C('cycles:integrator:volume_step_rate', 'Step Rate',
          when=(('cycles:integrator:volume_ray_marching', True),)),
        C('cycles:integrator:volume_max_steps', 'Max Steps',
          when=(('cycles:integrator:volume_ray_marching', True),)),
    ]),
    ('Film', [
        C('cycles:film:exposure', 'Exposure'),
        C('cycles:film:filter_type', 'Pixel Filter', PIXEL_FILTERS),
        C('cycles:film:filter_width', 'Pixel Filter Width'),
        C('cycles:background:transparent', 'Transparent Background'),
        C('cycles:background:transparent_glass', 'Transparent Glass',
          when=(('cycles:background:transparent', True),)),
        C('cycles:background:transparent_roughness_threshold', 'Roughness Threshold',
          when=(('cycles:background:transparent', True),
                ('cycles:background:transparent_glass', True)),
          help='Glass rougher than this stays opaque.'),
        ('Passes', [
            C('cycles:film:pass_alpha_threshold', 'Alpha Threshold',
              help='The Z, index, normal and UV passes skip surfaces more transparent than this.'),
            C('cycles:film:mist_start', 'Mist Start'),
            C('cycles:film:mist_depth', 'Mist Depth'),
            C('cycles:film:mist_falloff', 'Mist Falloff',
              help='1 linear, 2 quadratic, 0.5 inverse quadratic.'),
        ]),
    ]),
    ('Outlines', [
        C('cycles:outline:enable', 'Outlines',
          help='Lines along silhouettes and creases. The first render with them can take minutes '
               'to start on the GPU.'),
        C('cycles:outline:apply', 'Apply to Beauty', when=(('cycles:outline:enable', True),),
          help='Off: the lines are only in the Outline passes (AOVs) of final renders.'),
        C('cycles:outline:color', 'Color', when=(('cycles:outline:enable', True),)),
        C('cycles:outline:radius', 'Radius Scale', when=(('cycles:outline:enable', True),)),
        C('cycles:outline:intensity', 'Intensity', when=(('cycles:outline:enable', True),),
          help='Opacity of the lines, 0 to 10.'),
        C('cycles:outline:lines_aovs', 'Line Types to AOVs',
          when=(('cycles:outline:enable', True),),
          help='Also render the Contour, Crease and Depth Outline passes of the AOVs.'),
        ('Advanced', [
            C('cycles:outline:depth_threshold', 'Depth Threshold Scale',
              when=(('cycles:outline:enable', True),)),
            C('cycles:outline:depth_blend', 'Depth Blend',
              when=(('cycles:outline:enable', True),),
              help='0 keeps the width of the lines at any distance, 1 makes far lines thinner.'),
            C('cycles:outline:fit_min', 'Fit Min', when=(('cycles:outline:enable', True),)),
            C('cycles:outline:fit_max', 'Fit Max', when=(('cycles:outline:enable', True),)),
            C('cycles:outline:mode', 'Mode', OUTLINE_MODES,
              when=(('cycles:outline:enable', True),),
              help='Determined: a fixed pattern of rays, less noise. Random: rotated per point.'),
            C('cycles:outline:primary', 'Primary Rays', when=(('cycles:outline:enable', True),),
              help='Lines on surfaces the camera sees.'),
            C('cycles:outline:primary_samples', 'Primary Samples',
              when=(('cycles:outline:enable', True), ('cycles:outline:primary', True))),
            C('cycles:outline:primary_stencils', 'Primary Stencils',
              when=(('cycles:outline:enable', True), ('cycles:outline:primary', True))),
            C('cycles:outline:secondary', 'Secondary Rays',
              when=(('cycles:outline:enable', True),),
              help='Lines on surfaces seen in reflections and refractions.'),
            C('cycles:outline:secondary_samples', 'Secondary Samples',
              when=(('cycles:outline:enable', True), ('cycles:outline:secondary', True))),
            C('cycles:outline:secondary_stencils', 'Secondary Stencils',
              when=(('cycles:outline:enable', True), ('cycles:outline:secondary', True))),
        ]),
    ]),
    ('Simplify', [
        C('cycles:use_simplify', 'Simplify', help='Restarts the viewport render.'),
        C('cycles:simplify_subdivision', 'Max Subdivision Viewport',
          when=(('cycles:use_simplify', True),)),
        C('cycles:simplify_subdivision_render', 'Max Subdivision Render',
          when=(('cycles:use_simplify', True),)),
        C('cycles:texture_resolution', 'Texture Resolution Viewport',
          when=(('cycles:use_simplify', True),)),
        C('cycles:texture_resolution_render', 'Texture Resolution Render',
          when=(('cycles:use_simplify', True),)),
        C('cycles:volume_resolution', 'Volume Resolution', when=(('cycles:use_simplify', True),)),
        C('cycles:texture_limit', 'Texture Size Limit', TEXTURE_LIMITS,
          help='Also without Simplify. Restarts the viewport render.'),
        ('Culling', [
            C('cycles:use_camera_cull', 'Camera Culling', when=(('cycles:use_simplify', True),),
              help='Final renders, for objects with camera culling on.'),
            C('cycles:camera_cull_margin', 'Camera Cull Margin',
              when=(('cycles:use_simplify', True), ('cycles:use_camera_cull', True))),
            C('cycles:use_distance_cull', 'Distance Culling',
              when=(('cycles:use_simplify', True),)),
            C('cycles:distance_cull_margin', 'Cull Distance',
              when=(('cycles:use_simplify', True), ('cycles:use_distance_cull', True))),
        ]),
    ]),
    ('Subdivision', [
        C('cycles:preview_dicing_rate', 'Dicing Rate Viewport'),
        C('cycles:dicing_rate', 'Dicing Rate Render'),
        C('cycles:offscreen_dicing_scale', 'Offscreen Scale'),
        C('cycles:max_subdivisions', 'Max Subdivisions'),
    ]),
    ('Curves', [
        C('cycles:curve_shape', 'Shape', CURVE_SHAPES),
        C('cycles:curve_subdivisions', 'Curve Subdivisions',
          when=(('cycles:curve_shape', 'ribbon'),)),
    ]),
    ('Camera', [
        C('disableDepthOfField', 'Disable Depth of Field',
          help="Off: the depth of field of the viewport camera (Maya's or Arnold's)."),
        ('Bokeh', [
            C('cycles:camera:blades', 'Blades', when=(('disableDepthOfField', False),),
              help='Aperture blades, at least 3; 0 for a round bokeh.'),
            C('cycles:camera:blades_rotation', 'Rotation', when=(('disableDepthOfField', False),)),
            C('cycles:camera:aperture_ratio', 'Ratio', when=(('disableDepthOfField', False),),
              help='Distortion of an anamorphic lens.'),
        ]),
        ('Panorama', [
            C('cycles:camera:panorama_type', 'Panorama', PANORAMAS,
              help="The viewport and final renders use this instead of the camera's "
                   'projection.'),
            C('cycles:camera:fisheye_fov', 'Fisheye Field of View'),
            C('cycles:camera:fisheye_lens', 'Fisheye Lens (mm)',
              when=(('cycles:camera:panorama_type', 'fisheye_equisolid'),)),
            C('cycles:camera:latitude_min', 'Latitude Min',
              when=(('cycles:camera:panorama_type', 'equirectangular'),)),
            C('cycles:camera:latitude_max', 'Latitude Max',
              when=(('cycles:camera:panorama_type', 'equirectangular'),)),
            C('cycles:camera:longitude_min', 'Longitude Min',
              when=(('cycles:camera:panorama_type', 'equirectangular'),)),
            C('cycles:camera:longitude_max', 'Longitude Max',
              when=(('cycles:camera:panorama_type', 'equirectangular'),)),
        ]),
    ]),
    ('Override', [
        C('cycles:material_override', 'Material Override', OVERRIDES,
          help='Clay renders every surface grey diffuse, keeping displacement and volumes.'),
        C('cycles:override_lighting', 'Override Lighting', LIGHTING_OVERRIDES,
          help='Also final renders. Turns the lights and the world off: Emissive Objects light '
               'the scene alone, with a light along the camera (Headlight), or in a white world '
               '(Dome Light).'),
        ('Viewport Lighting', [
            C('lighting_mode', 'Lighting', VIEWPORT_LIGHTING,
              when=(('cycles:override_lighting', 'off'),),
              help='Cycles viewports only: final renders use the lights of the scene.'),
            C('cycles:viewport_studio_light', 'Studio Light', STUDIO_LIGHTS,
              when=(('cycles:override_lighting', 'off'), ('lighting_mode', STUDIO_LIGHT)),
              help="Blender's studio HDRIs, an image file, or a white world."),
            C('cycles:viewport_studio_file', 'File',
              when=(('cycles:override_lighting', 'off'), ('lighting_mode', STUDIO_LIGHT),
                    ('cycles:viewport_studio_light', 'file')),
              help='Latitude-longitude image of the File studio light.'),
            C('cycles:viewport_studio_strength', 'Strength',
              when=(('cycles:override_lighting', 'off'), ('lighting_mode', STUDIO_LIGHT))),
            C('cycles:viewport_studio_rotation', 'Rotation',
              when=(('cycles:override_lighting', 'off'), ('lighting_mode', STUDIO_LIGHT))),
            C('cycles:viewport_studio_opacity', 'World Opacity',
              when=(('cycles:override_lighting', 'off'), ('lighting_mode', STUDIO_LIGHT)),
              help='How much the camera sees of the studio light.'),
        ]),
    ]),
    ('Performance', [
        C('cycles:threads', 'Threads', help='CPU threads, 0 for all. Restarts the render.'),
        C('cycles:use_resolution_divider', 'Start at Low Resolution'),
        C('cycles:pixel_size', 'Pixel Size', PIXEL_SIZES,
          help='Larger viewport pixels render faster. Restarts the viewport render.'),
        C('cycles:tile_size', 'Tile Size', help='Final renders.'),
        ('Acceleration Structure', [
            C('cycles:use_spatial_splits', 'Use Spatial Splits', help='CPU (Embree) only.'),
            C('cycles:use_compact_bvh', 'Use Compact BVH', help='CPU (Embree) only.'),
            C('cycles:bvh_time_steps', 'BVH Time Steps', help='CUDA only, with motion blur.'),
            C('cycles:use_curves_bvh', 'Use Curves BVH', help='CUDA only.'),
        ]),
        ('Texture Cache', [
            C('cycles:use_texture_cache', 'Texture Cache',
              help='Use tiled and mipmapped .tx files.'),
            C('cycles:auto_texture_cache', 'Auto Generate',
              when=(('cycles:use_texture_cache', True),)),
            C('cycles:texture_cache_path', 'Cache Directory',
              when=(('cycles:use_texture_cache', True),)),
        ]),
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
    """The saved preference, else the user's CYCLES_DEVICE."""
    if cmds.optionVar(exists=DEVICE_VAR):
        return cmds.optionVar(query=DEVICE_VAR)
    # With MEL: Python's environment does not see variables set with putenv.
    return (mel.eval('getenv "CYCLES_DEVICE"') or 'AUTO').upper()


def apply_device():
    """Cycles picks the device from CYCLES_DEVICE when a viewport starts rendering. Batch renders
    keep the environment's (Render -device)."""
    if not cmds.about(batch=True) and cmds.optionVar(exists=DEVICE_VAR):
        os.environ['CYCLES_DEVICE'] = device()


def set_device(value):
    cmds.optionVar(stringValue=(DEVICE_VAR, value))
    apply_device()
    sync_device()
    restart_viewports()


def sync_device(*_):
    """A cycles:device render setting, when the delegate has one, wins over CYCLES_DEVICE: give
    it the device preference too."""
    if cmds.about(batch=True) or not ensure_globals() or not _exists('cycles:device'):
        return
    if _value('cycles:device') != device():
        with keep_unmodified():
            set_setting('cycles:device', device())


# Scene

def sync_scene(*_):
    """Settings that follow the Maya scene."""
    setting_scope.repair()  # First: ensure_globals makes the settings from the user's defaults.
    if not ensure_globals():
        return
    z_up = cmds.upAxis(query=True, axis=True) == 'z'
    if bool(cmds.getAttr('%s.%s' % (GLOBALS, attr_name('cycles:world:z_up')))) != z_up:
        with keep_unmodified():
            set_setting('cycles:world:z_up', z_up)


# Window

def _plug(key):
    return '%s.%s' % (GLOBALS, attr_name(key))


def _exists(key):
    return cmds.attributeQuery(attr_name(key), node=GLOBALS, exists=True)


def _value(key):
    return cmds.getAttr(_plug(key)) if _exists(key) else None


def _control(key, label, items=None, help=None):
    if items:
        value = cmds.getAttr(_plug(key))
        # A menu of the delegate's values: strings, or integers of Cycles enums
        if isinstance(items[0][1], str) != isinstance(value, str) and value is not None:
            return None
        menu = cmds.optionMenuGrp(label=label, changeCommand=partial(_set_item, key, items),
                                  annotation=help or '')
        for name, _ in items:
            cmds.menuItem(label=name)
        values = [v for _, v in items]
        value = '' if value is None else value  # getAttr of an empty string attribute
        if value in values:
            cmds.optionMenuGrp(menu, edit=True, select=values.index(value) + 1)
        return menu
    control = cmds.attrControlGrp(attribute=_plug(key), label=label,
                                  changeCommand=partial(_changed, key))
    if help:
        cmds.attrControlGrp(control, edit=True, annotation=help)
    return control


def _set_item(key, items, label):
    value = dict(items)[label]
    set_setting(key, value)
    if key == 'cycles:world:type':
        _update_world_controls()
    _after_change(key)


def _changed(key, *_):
    if attr_name(key) in changed_settings:  # Else _sync was faster.
        apply_setting(key)
        _after_change(key)


def _after_change(key):
    if key in SESSION:
        restart_viewports()
    if key == 'cycles:use_animated_seed':
        sync_frame()
    _update_enabled()


_enabled_controls = []
# Controls of the window by setting (None: no control for the attribute's type)
_controls = {}


def _update_enabled():
    for control, when in _enabled_controls:
        if cmds.control(control, exists=True) or cmds.layout(control, exists=True):
            cmds.control(control, edit=True,
                         enable=all(_value(k) == v for k, v in when))


def _build(entries):
    """Controls and collapsed sub-panels of a panel, leaving out settings the delegate lacks."""
    for entry in entries:
        if isinstance(entry, tuple):
            label, children = entry
            cmds.frameLayout(label=label, collapsable=True, collapse=True, marginWidth=6,
                             marginHeight=4)
            _build(children)
            cmds.setParent('..')
            continue
        if not _exists(entry['key']):
            continue
        items, tip = entry['items'], entry['help']
        if (items is DENOISERS or items is UPSCALES) and not delegate.has_dlss():
            if items is UPSCALES:
                continue
            items, tip = DENOISERS[:2], None
        control = _control(entry['key'], entry['label'], items, tip)
        _controls[entry['key']] = control
        if control and entry['when']:
            _enabled_controls.append((control, entry['when']))


class _Sync(Watcher):
    """Render settings changed by others than this window (undo, setAttr): mayaHydra does not follow
    its attributes."""

    def trigger(self, node):
        return om.MNodeMessage.addAttributeChangedCallback(node.object(), self.on_attribute)

    def on_attribute(self, message, plug, *_):
        # mayaHydra reads the settings of an opened scene itself.
        if message & om.MNodeMessage.kAttributeSet and \
                not maya.OpenMaya.MFileIO.isReadingFile():
            name = (plug.parent() if plug.isChild else plug).partialName(useLongNames=True)
            if name.startswith(RENDERER + '__'):
                changed_settings.add(name)
                self.schedule()

    def run(self):
        if not self.callbacks:
            return
        if self.rescan:
            self.rescan = False
            selection = om.MSelectionList()
            selection.add(GLOBALS)
            self.watch_only([(selection.getDependNode(0),)])
        for key in apply_changed():
            _after_change(key)


_sync = _Sync()


def apply_changed():
    """Send the changed and the animated settings to the render delegate, the changed keys."""
    if not cmds.pluginInfo('mayaHydra', query=True, loaded=True):
        return []
    names = set(changed_settings)
    changed_settings.clear()
    driven = cmds.listConnections(GLOBALS, source=True, destination=False, connections=True,
                                  plugs=True) or []
    for plug in driven[::2]:
        name = plug.split('.', 1)[1]
        if name.startswith(RENDERER + '__'):
            # The channels of colors are animated one by one.
            names.update(cmds.attributeQuery(name, node=GLOBALS, listParent=True) or [name])
    keys = [name.split('__', 1)[1].replace('_mtohns_', ':') for name in sorted(names)]
    keys = [key for key in keys if _exists(key)]
    for key in keys:
        apply_setting(key)
    return keys


def sync_frame(*_):
    """The current frame for the animated seed, not in the undo queue."""
    key = 'houdini:frame'
    if not _exists(key) or not _value('cycles:use_animated_seed'):
        return
    frame = cmds.currentTime(query=True)
    if _value(key) != frame:
        selection = om.MSelectionList()
        selection.add(_plug(key))
        selection.getPlug(0).setFloat(frame)
        apply_setting(key)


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
    from . import render
    render.final_controls()

    cmds.frameLayout(label='Device', collapsable=True, marginWidth=6, marginHeight=4)
    menu = cmds.optionMenuGrp(label='Device',
                              changeCommand=lambda label: set_device(dict(DEVICES)[label]))
    for name, _ in DEVICES:
        cmds.menuItem(label=name)
    values = [v for _, v in DEVICES]
    if device() in values:
        cmds.optionMenuGrp(menu, edit=True, select=values.index(device()) + 1)
    del _enabled_controls[:]
    _controls.clear()
    _build(DEVICE_SETTINGS)
    cmds.text(label='Viewports restart rendering when the device changes.', align='left')
    cmds.button(label='Restart Viewport Render', command=lambda *_: restart_viewports())
    cmds.setParent('..')

    for section, controls in SECTIONS:
        cmds.frameLayout(label=section, collapsable=True, marginWidth=6, marginHeight=4)
        _build(controls)
        cmds.setParent('..')
    _update_enabled()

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

    cmds.showWindow(WINDOW)


# Menu

def _build_menu():
    if cmds.about(batch=True):
        return
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)
    main = mel.eval('$tmp = $gMainWindow')
    cmds.menu(MENU, label='Cycles', parent=main, tearOff=True)
    cmds.menuItem(label='Render Settings...', command=show)
    cmds.menuItem(label='Render Viewport with Cycles', command=_render_viewport)
    cmds.menuItem(label='Restart Viewport Render', command=lambda *_: restart_viewports())
    from . import lightmix, materials, volume
    cmds.menuItem(label='Light Mixer...', command=lightmix.show,
                  annotation='Balance the light groups in the Cycles viewport')
    cmds.menuItem(divider=True)
    cmds.menuItem(label='Translate Maya Materials', checkBox=materials.enabled(),
                  annotation='Send Maya shading networks to Cycles as MaterialX (off: '
                             "mayaHydra's UsdPreviewSurface translation)",
                  command=lambda value: materials.set_enabled(value))
    cmds.menuItem(label='Update Materials', command=lambda *_: materials.sync_all())
    cmds.menuItem(divider=True)
    cmds.menuItem(label='Import OpenVDB Volume...', command=volume.import_volume,
                  annotation='USD stage of a .vdb file or sequence, or of the selected aiVolumes')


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
    variable = mel.eval('getenv "CYCLES_DEVICE"')
    apply_device()
    if variable and not cmds.about(batch=True) and cmds.optionVar(exists=DEVICE_VAR):
        om.MGlobal.displayInfo(
            'Cycles: device %s, saved in Cycles > Render Settings. It wins over the environment '
            'variable CYCLES_DEVICE=%s' % (device(), variable))
    # The option box of the viewport Renderer menu entry opens this window instead of mayaHydra's
    # list of every setting.
    mel.eval('global proc %sOptionBox() '
             '{ python("import maCycles.settings; maCycles.settings.show()"); }'
             % ('mayaHydraRenderOverride_' + RENDERER))
    _build_menu()
    sync_scene()
    sync_device()
    for event in ('SceneOpened', 'NewSceneOpened'):
        _jobs.append(cmds.scriptJob(event=(event, sync_scene)))
        _jobs.append(cmds.scriptJob(event=(event, sync_device)))
        from . import bake
        _jobs.append(cmds.scriptJob(event=(event, bake.reset)))
    _jobs.append(cmds.scriptJob(event=('timeChanged', sync_frame)))
    # User defaults from versions that let mayaHydra keep them.
    for name in cmds.optionVar(list=True) or []:
        if name.startswith(RENDERER + '__'):
            cmds.optionVar(remove=name)
    _sync.start()
    _sync.run()  # Batch mode has no event loop.


def shutdown():
    _sync.stop()
    for job in filter(None, _jobs):  # scriptJob returns None in batch mode.
        if cmds.scriptJob(exists=job):
            cmds.scriptJob(kill=job, force=True)
    del _jobs[:]
    for ui in (MENU, WINDOW, 'maCyclesBake', 'maCyclesLightMixer'):
        if cmds.menu(ui, exists=True):
            cmds.deleteUI(ui)
        elif cmds.window(ui, exists=True):
            cmds.deleteUI(ui)

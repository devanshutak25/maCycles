# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles light and object settings of Maya nodes, and the Maya light attributes mayaHydra does
not pass to Hydra.

mayaHydra gives Hydra only the intensity, color, radius, size, angle and spot cone of Maya lights,
and no per-object attributes. This module adds Cycles attributes (extension attributes, "Cycles"
section of the Attribute Editor) to lights, shapes and transforms, reads them with the Maya light
attributes (shadow color, emit diffuse/specular, penumbra, dropoff, area normalize) and Arnold's
(aiExposure, aiSpread, aiCastShadows...), and sends the non-default values to hdCycles.dll with
HdCyclesSetPrimOverrides (ctypes): a JSON object of Maya DAG paths, as mayaHydra names its prims,
to light inputs and "primvars:cycles:object:*" primvars. The delegate applies an entry to the DAG
children too (Cycles attributes of a group pass down), the nearest entry wins, and syncs the prims
of changed entries again.
"""

import collections
import ctypes
import json

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import cycles_panels, defer

LIGHT = 'light'
OBJECT = 'object'
DISPLACEMENT = 'displacement'

# Blender's defaults, except that lights are not visible to the camera (Maya and Arnold), like the
# delegate's default for USD lights.
# key: the delegate's setting ('' when the attribute has code of its own below).
# combined: Maya and Arnold attributes of the same meaning; one that is not the default is enough
# (a visibility that is off, a holdout that is on).
# limits: flags of addExtension.
Attribute = collections.namedtuple(
    'Attribute', 'name type default label applies key combined limits', defaults=('', (), {}))
ATTRIBUTES = [Attribute(*row) for row in (
    ('cyclesCastShadow', 'bool', True, 'Cast Shadow', LIGHT, '', ('aiCastShadows',)),
    ('cyclesUseMis', 'bool', True, 'Multiple Importance', LIGHT, 'use_mis'),
    ('cyclesUseCaustics', 'bool', False, 'Shadow Caustics', LIGHT, 'use_caustics'),
    ('cyclesMaxBounces', 'long', 1024, 'Max Bounces', LIGHT, 'max_bounces', (),
     {'minValue': 0, 'softMaxValue': 1024}),
    ('cyclesSoftFalloff', 'bool', True, 'Soft Falloff', LIGHT),
    ('cyclesSpread', 'float', 180.0, 'Spread', LIGHT, '', (), {'minValue': 0.0, 'maxValue': 180.0}),
    ('cyclesIsPortal', 'bool', False, 'Portal', LIGHT),
    ('cyclesUseMayaDecay', 'bool', False, 'Use Maya Decay Rate', LIGHT),
    ('cyclesVisibleCamera', 'bool', False, 'Camera', LIGHT, 'visible_camera'),
    ('cyclesVisibleDiffuse', 'bool', True, 'Diffuse', LIGHT, 'visible_diffuse'),
    ('cyclesVisibleGlossy', 'bool', True, 'Glossy', LIGHT, 'visible_glossy'),
    ('cyclesVisibleTransmission', 'bool', True, 'Transmission', LIGHT, 'visible_transmission'),
    ('cyclesVisibleVolumeScatter', 'bool', True, 'Volume Scatter', LIGHT,
     'visible_volume_scatter'),
    ('cyclesLightGroup', 'string', '', 'Light Group', LIGHT, 'lightgroup'),

    ('cyclesVisibleCamera', 'bool', True, 'Camera', OBJECT, 'visible_camera',
     ('primaryVisibility',)),
    ('cyclesVisibleDiffuse', 'bool', True, 'Diffuse', OBJECT, 'visible_diffuse',
     ('aiVisibleInDiffuseReflection',)),
    ('cyclesVisibleGlossy', 'bool', True, 'Glossy', OBJECT, 'visible_glossy',
     ('visibleInReflections', 'aiVisibleInSpecularReflection')),
    ('cyclesVisibleTransmission', 'bool', True, 'Transmission', OBJECT, 'visible_transmission',
     ('visibleInRefractions', 'aiVisibleInSpecularTransmission')),
    ('cyclesVisibleVolumeScatter', 'bool', True, 'Volume Scatter', OBJECT,
     'visible_volume_scatter', ('aiVisibleInVolume',)),
    ('cyclesVisibleShadow', 'bool', True, 'Shadow', OBJECT, 'visible_shadow', ('castsShadows',)),
    ('cyclesVisibleRaycast', 'bool', True, 'Raycast', OBJECT, 'visible_raycast'),
    ('cyclesHoldout', 'bool', False, 'Holdout', OBJECT, 'use_holdout', ('aiMatte',)),
    ('cyclesShadowCatcher', 'bool', False, 'Shadow Catcher', OBJECT, 'is_shadow_catcher'),
    ('cyclesCausticsCaster', 'bool', False, 'Cast Shadow Caustics', OBJECT, 'is_caustics_caster'),
    ('cyclesCausticsReceiver', 'bool', False, 'Receive Shadow Caustics', OBJECT,
     'is_caustics_receiver'),
    ('cyclesPassIndex', 'long', 0, 'Pass Index', OBJECT, 'pass_id', (),
     {'minValue': 0, 'softMaxValue': 16}),
    ('cyclesDielectricPriority', 'long', -1, 'Dielectric Priority', OBJECT,
     'dielectric_priority', (), {'minValue': -1, 'softMaxValue': 100}),
    ('cyclesLightGroup', 'string', '', 'Light Group', OBJECT, 'lightgroup'),
    ('cyclesUseMotionBlur', 'bool', True, 'Motion Blur', OBJECT, 'use_motion_blur'),
    ('cyclesMotionSteps', 'long', 0, 'Motion Steps', OBJECT, 'motion_steps', (),
     {'minValue': 0, 'softMaxValue': 16}),
    ('cyclesUseAdaptiveSubdivision', 'bool', False, 'Adaptive Subdivision', OBJECT,
     'use_adaptive_subdivision'),
    ('cyclesDicingRate', 'float', 1.0, 'Dicing Rate', OBJECT, 'dicing_rate', (),
     {'minValue': 0.1, 'softMaxValue': 10.0}),
    ('cyclesCameraCull', 'bool', False, 'Camera Culling', OBJECT, 'use_camera_cull'),
    ('cyclesDistanceCull', 'bool', False, 'Distance Culling', OBJECT, 'use_distance_cull'),
    ('cyclesAoDistance', 'float', 0.0, 'AO Distance', OBJECT, 'ao_distance', (),
     {'minValue': 0.0, 'softMaxValue': 100.0}),
    ('cyclesTerminatorGeometryOffset', 'float', 0.1, 'Shadow Terminator Geometry Offset', OBJECT,
     'shadow_terminator_geometry_offset', (), {'minValue': 0.0, 'maxValue': 1.0}),
    ('cyclesTerminatorShadingOffset', 'float', 0.0, 'Shadow Terminator Shading Offset', OBJECT,
     'shadow_terminator_shading_offset', (), {'minValue': 0.0, 'maxValue': 1.0}),
    ('cyclesOutlines', 'bool', True, 'Outlines', OBJECT),

    # Read by materials.py (_displacement_method), not sent as an override.
    ('cyclesDisplacementMethod', 'enum', 'Both:Bump:Displacement', 'Displacement Method',
     DISPLACEMENT),
)]
# Extension attributes: every node of these types has them, files keep the changed values.
NODE_TYPES = {LIGHT: ['light'], OBJECT: ['transform', 'mesh', 'nurbsSurface', 'nurbsCurve'],
              DISPLACEMENT: ['displacementShader', 'cyclesDisplacement',
                             'cyclesVectorDisplacement']}
SHAPES = ('mesh', 'nurbsSurface', 'nurbsCurve')
# Arnold's lights (MtoA), when loaded: only their ai* attributes are read.
ARNOLD_LIGHTS = ('aiAreaLight', 'aiMeshLight', 'aiPhotometricLight', 'aiSkyDomeLight',
                 'aiLightPortal')

# Maya and Arnold attributes the code of light_settings reads.
_LIGHT_ATTRS = {
    'shadowColor', 'shadowColorR', 'shadowColorG', 'shadowColorB', 'emitDiffuse', 'emitSpecular',
    'decayRate', 'coneAngle', 'penumbraAngle', 'dropoff', 'normalize', 'aiExposure', 'aiNormalize',
    'aiSpread', 'aiDiffuse', 'aiSpecular', 'aiVolume', 'aiMaxBounces', 'aiAov', 'aiDecayType',
}
# All attributes the settings read, for the attribute changed callbacks.
WATCHED = _LIGHT_ATTRS.union(*((a.name, *a.combined) for a in ATTRIBUTES))

_warned = set()


# Attributes

def register_attributes():
    """Add the Cycles extension attributes (once per Maya session, they outlive the plug-in)."""
    for name, kind, default, nice, applies, _, _, limits in ATTRIBUTES:
        for node_type in NODE_TYPES[applies]:
            if applies == DISPLACEMENT and node_type not in cmds.allNodeTypes():
                continue  # The plug-in's nodes are not registered (tests of this module alone).
            if cmds.attributeQuery(name, type=node_type, exists=True):
                continue
            flags = {'nodeType': node_type, 'longName': name, 'niceName': nice, **limits}
            if kind == 'string':
                flags['dataType'] = 'string'
            elif kind == 'enum':
                flags.update(attributeType='enum', enumName=default)
            else:
                flags['attributeType'] = kind
                flags['defaultValue'] = default
            cmds.addExtension(**flags)


def _ae_content(node):
    """The Cycles section of the Attribute Editor (AETemplateCustomContent hook)."""
    try:
        node_type = cmds.nodeType(node)
    except RuntimeError:
        return
    if node_type in NODE_TYPES[DISPLACEMENT]:
        if cmds.attributeQuery('cyclesDisplacementMethod', node=node, exists=True):
            cmds.editorTemplate(beginLayout='Cycles', collapse=False)
            cmds.editorTemplate(addControl='cyclesDisplacementMethod')
            cmds.editorTemplate(endLayout=True)
        return
    light = 'light' in (cmds.nodeType(node, inherited=True) or [])
    applies = LIGHT if light else OBJECT
    if not light and node_type not in SHAPES and node_type != 'transform':
        return
    names = [a[0] for a in ATTRIBUTES if a[4] == applies]
    if not cmds.attributeQuery(names[0], node=node, exists=True):
        return
    if light:
        sphere = node_type in ('pointLight', 'spotLight')
        area = node_type == 'areaLight'
        skip = {'cyclesSoftFalloff'} if not sphere else set()
        if not area:
            skip |= {'cyclesSpread', 'cyclesIsPortal'}
        if node_type in ('directionalLight', 'ambientLight'):
            skip.add('cyclesUseMayaDecay')
    else:
        skip = set()
    visibility = [n for n in names if n.startswith('cyclesVisible') and n not in skip]
    others = [n for n in names if not n.startswith('cyclesVisible') and n not in skip]
    cmds.editorTemplate(beginLayout='Cycles', collapse=True)
    cmds.editorTemplate(beginLayout='Ray Visibility', collapse=False)
    for name in visibility:
        cmds.editorTemplate(addControl=name)
    cmds.editorTemplate(endLayout=True)
    for name in others:
        cmds.editorTemplate(addControl=name)
    cmds.editorTemplate(endLayout=True)


# Settings of a node

def _get(fn, name, default):
    """Value of a plug of the node, `default` without the attribute."""
    if not fn.hasAttribute(name):
        return default
    plug = fn.findPlug(name, False)
    if isinstance(default, bool):
        return plug.asBool()
    if isinstance(default, int):
        return plug.asInt()
    if isinstance(default, float):
        return plug.asFloat()
    if isinstance(default, str):
        return plug.asString()
    return default


def _angle(fn, name, default):
    """An angle attribute in degrees."""
    if not fn.hasAttribute(name):
        return default
    return fn.findPlug(name, False).asMAngle().asDegrees()


def _color(fn, name):
    if not fn.hasAttribute(name):
        return (0.0, 0.0, 0.0)
    plug = fn.findPlug(name, False)
    return tuple(plug.child(i).asFloat() for i in range(3))


def _table_settings(fn, applies, prefix):
    """The settings of ATTRIBUTES that are not the default, and the values of the attributes
    without a key that are not."""
    settings, others = {}, {}
    for name, _, default, _, node, key, combined, _ in ATTRIBUTES:
        if node != applies:
            continue
        for attribute in (name, *combined):
            value = _get(fn, attribute, default)
            # Plugs hold single floats: their 0.1 is not Python's.
            if abs(value - default) > 1e-6 if isinstance(default, float) else value != default:
                if key:
                    settings[prefix + key] = value
                else:
                    others[name] = value
                break
    return settings, others


def light_settings(fn):
    """Light inputs of a Maya (or Arnold) light that differ from what mayaHydra and the delegate
    give it."""
    node_type = fn.typeName
    prefix = 'inputs:cycles:light:'
    settings, others = _table_settings(fn, LIGHT, prefix)

    if 'cyclesCastShadow' in others:
        settings['shadow:enable'] = False
    else:
        shadow = _color(fn, 'shadowColor')
        if any(shadow):
            settings['shadow:color'] = list(shadow)

    # Emit Diffuse / Specular times Arnold's multipliers. The delegate reads both multipliers 0
    # as not authored (mayaHydra sends 0 and 0): both off turn off the light's rays instead.
    diffuse = float(_get(fn, 'emitDiffuse', True)) * _get(fn, 'aiDiffuse', 1.0)
    specular = float(_get(fn, 'emitSpecular', True)) * _get(fn, 'aiSpecular', 1.0)
    if diffuse == 0.0 and specular == 0.0:
        settings[prefix + 'visible_diffuse'] = settings[prefix + 'visible_glossy'] = False
    elif diffuse != 1.0 or specular != 1.0:
        settings['diffuse'] = diffuse
        settings['specular'] = specular
    if _get(fn, 'aiVolume', 1.0) == 0.0:
        settings[prefix + 'visible_volume_scatter'] = False

    exposure = _get(fn, 'aiExposure', 0.0)
    if exposure != 0.0:
        settings['exposure'] = exposure
    if node_type in ('areaLight', 'aiAreaLight') and not (
            _get(fn, 'normalize', True) and _get(fn, 'aiNormalize', True)):
        settings['normalize'] = False

    # Decay: Cycles lights fall off physically (quadratic), like Arnold, which ignores Maya's
    # Decay Rate; Arnold's constant decay type, or Maya's Decay Rate when asked for.
    if node_type not in ('directionalLight', 'ambientLight'):
        falloff = None
        if 'cyclesUseMayaDecay' in others and fn.hasAttribute('decayRate'):
            decay = _get(fn, 'decayRate', 2)
            falloff = ('Constant', 'Linear', 'Quadratic', 'Quadratic')[min(max(decay, 0), 3)]
            if decay == 3 and fn.name() not in _warned:
                _warned.add(fn.name())
                om.MGlobal.displayWarning('Cycles: %s: cubic decay is not supported, rendering '
                                          'quadratic decay' % fn.name())
        elif fn.hasAttribute('aiDecayType') and _get(fn, 'aiDecayType', 1) == 0:
            falloff = 'Constant'
        if falloff and falloff != 'Quadratic':
            settings['falloff'] = falloff

    if node_type == 'spotLight':
        # Penumbra: the cone widens (or narrows) by it, the edge fades over it; Dropoff is a
        # cos^dropoff falloff from the axis, USD's focus.
        half = _angle(fn, 'coneAngle', 40.0) * 0.5
        penumbra = _angle(fn, 'penumbraAngle', 0.0)
        outer = min(max(half + max(penumbra, 0.0), 1e-3), 90.0)
        if penumbra != 0.0:
            settings['shaping:cone:angle'] = outer
            settings['shaping:cone:softness'] = min(abs(penumbra) / outer, 1.0)
        dropoff = _get(fn, 'dropoff', 0.0)
        if dropoff > 0.0:
            settings['shaping:focus'] = dropoff
    if node_type in ('pointLight', 'spotLight') and 'cyclesSoftFalloff' not in others:
        settings[prefix + 'use_soft_falloff'] = True
    if node_type in ('areaLight', 'aiAreaLight'):
        spread = others.get('cyclesSpread',
                            180.0 * min(max(_get(fn, 'aiSpread', 1.0), 0.0), 1.0))
        if spread != 180.0:
            settings[prefix + 'spread'] = spread
        if 'cyclesIsPortal' in others:
            settings[prefix + 'is_portal'] = True

    # Arnold's, unless the Cycles attribute is set (999 is Arnold's default, 1024 is Cycles').
    bounces = _get(fn, 'aiMaxBounces', 999)
    if bounces not in (999, 1024):
        settings.setdefault(prefix + 'max_bounces', bounces)
    group = _get(fn, 'aiAov', 'default')
    if group not in ('', 'default'):
        settings.setdefault(prefix + 'lightgroup', group)
    return settings


def object_settings(fn):
    """Object primvars of a shape or transform: its Cycles attributes, and Maya's Render Stats and
    Arnold's visibility of shapes. Entries of transforms apply to their children."""
    prefix = 'primvars:cycles:object:'
    settings, others = _table_settings(fn, OBJECT, prefix)
    if 'cyclesOutlines' in others:
        settings['primvars:karma:object:outline_enable'] = 0.0
    # A group's light group is also the one of its lights.
    if fn.typeName == 'transform' and prefix + 'lightgroup' in settings:
        settings['inputs:cycles:light:lightgroup'] = settings[prefix + 'lightgroup']
    return settings


def is_light(obj):
    return obj.hasFn(om.MFn.kLight) or om.MFnDependencyNode(obj).typeName in ARNOLD_LIGHTS


def settings_of(obj):
    fn = om.MFnDependencyNode(obj)
    return light_settings(fn) if is_light(obj) else object_settings(fn)


def prim_path(dag_path):
    """mayaHydra's name of a DAG path ("|" as "/", ":", "," and ";" as "_"; hydraUtils.cpp
    SanitizeNameForSdfPath, mayaHydra 0.7.3)."""
    name = dag_path.fullPathName()
    for old, new in (('|', '/'), (':', '_'), (',', '_'), (';', '_')):
        name = name.replace(old, new)
    return name


def scene_nodes():
    """The lights, shapes and transforms whose settings are read."""
    types = ['light', 'transform'] + list(SHAPES)
    types += [t for t in ARNOLD_LIGHTS if t in (cmds.allNodeTypes() or [])]
    selection = om.MSelectionList()
    for node in cmds.ls(type=types, long=True) or []:
        try:
            selection.add(node)
        except RuntimeError:
            pass
    return [selection.getDependNode(i) for i in range(selection.length())]


# Sync with the delegate

def _remove(callback):
    try:
        om.MMessage.removeCallback(callback)
    except RuntimeError:
        pass


class _Sync(object):
    """Entries by node, kept current by attribute callbacks; DAG changes rescan the scene.

    shortcut: any rename, reparent, new or deleted DAG node rescans every node (about 0.1 s per
    thousand nodes); track the changed nodes if big scenes edit their hierarchy interactively.
    """

    def __init__(self):
        self.callbacks = []
        self.node_callbacks = {}
        self.entries = {}  # handle hash -> (paths, settings)
        self.dirty = set()
        self.rescan = False
        self.pushed = None
        self.text = '{}'
        self.changed = True
        self.scheduled = False
        self.retrying = False

    def start(self):
        if self.callbacks:
            return
        for message in (om.MSceneMessage.kAfterOpen, om.MSceneMessage.kAfterNew,
                        om.MSceneMessage.kAfterImport, om.MSceneMessage.kAfterCreateReference,
                        om.MSceneMessage.kAfterLoadReference,
                        om.MSceneMessage.kAfterUnloadReference,
                        om.MSceneMessage.kAfterRemoveReference):
            self.callbacks.append(om.MSceneMessage.addCallback(message, self.on_rescan))
        self.callbacks.append(om.MDGMessage.addNodeAddedCallback(self.on_rescan, 'dagNode'))
        self.callbacks.append(om.MDGMessage.addNodeRemovedCallback(self.on_rescan, 'dagNode'))
        self.callbacks.append(om.MDagMessage.addAllDagChangesCallback(self.on_rescan))
        self.callbacks.append(om.MNodeMessage.addNameChangedCallback(om.MObject.kNullObj,
                                                                     self.on_rename))
        self.on_rescan()

    def stop(self):
        for callback in self.callbacks + [c for _, c in self.node_callbacks.values()]:
            _remove(callback)
        self.callbacks = []
        self.node_callbacks = {}
        self.entries = {}
        self.dirty.clear()
        self.text = '{}'
        self.changed = True

    def schedule(self):
        if not self.scheduled:
            self.scheduled = True
            defer(self.push)

    def on_rescan(self, *_):
        self.rescan = True
        self.changed = True
        self.schedule()

    def on_rename(self, node, *_):
        if node.hasFn(om.MFn.kDagNode):
            self.on_rescan()

    def on_attribute(self, message, plug, other, handle):
        if not message & (om.MNodeMessage.kAttributeSet | om.MNodeMessage.kConnectionMade |
                          om.MNodeMessage.kConnectionBroken):
            return
        if plug.partialName(useLongNames=True) in WATCHED and handle.isValid():
            self.dirty.add(handle.hashCode())
            self.changed = True
            self.schedule()

    def _update(self, key, obj):
        settings = settings_of(obj)
        if settings:
            paths = [prim_path(p) for p in om.MDagPath.getAllPathsTo(obj)]
            self.entries[key] = (paths, settings)
        else:
            self.entries.pop(key, None)

    def flush(self):
        """Bring the entries up to date, the JSON of all entries."""
        if not self.changed:
            return self.text
        self.changed = False
        if self.rescan:
            self.rescan = False
            self.dirty.clear()
            self.entries = {}
            seen = set()
            for obj in scene_nodes():
                handle = om.MObjectHandle(obj)
                key = handle.hashCode()
                seen.add(key)
                old = self.node_callbacks.get(key)
                if old is None or not old[0].isValid() or old[0].object() != obj:
                    if old is not None:
                        _remove(old[1])
                    self.node_callbacks[key] =(handle, om.MNodeMessage.addAttributeChangedCallback(
                        obj, self.on_attribute, handle))
                self._update(key, obj)
            for key in list(self.node_callbacks):
                if key not in seen:
                    _remove(self.node_callbacks.pop(key)[1])
        for key in self.dirty:
            handle = self.node_callbacks.get(key, (None,))[0]
            if handle is not None and handle.isValid():
                self._update(key, handle.object())
        self.dirty.clear()
        overrides = {}
        for paths, settings in self.entries.values():
            for path in paths:
                overrides[path] = settings
        self.text = json.dumps(overrides, sort_keys=True)
        return self.text

    def push(self, refresh=True):
        """Send the overrides to the render delegate when they changed (and it is loaded)."""
        self.scheduled = False
        if not self.callbacks:
            return
        text = self.flush()
        if text == self.pushed:
            return
        dll = delegate()
        if not dll:
            # mayaHydra loads the delegate at the first draw of a Cycles viewport: try again.
            if text != '{}' and not self.retrying and not cmds.about(batch=True) and                     cycles_panels():
                from PySide6.QtCore import QTimer
                self.retrying = True
                QTimer.singleShot(1000, self.retry)
            return
        if dll.HdCyclesSetPrimOverrides(text.encode('utf-8')) < 0:
            om.MGlobal.displayWarning('Cycles: the light and object settings were not applied')
            return
        self.pushed = text
        if refresh and not cmds.about(batch=True):
            cmds.refresh()

    def retry(self):
        self.retrying = False
        self.push()


_sync = _Sync()


def delegate():
    """hdCycles.dll once mayaHydra has loaded it and it has HdCyclesSetPrimOverrides, else None."""
    kernel32 = ctypes.windll.kernel32
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    handle = kernel32.GetModuleHandleW('hdCycles.dll')
    if not handle:
        return None
    dll = ctypes.CDLL('hdCycles.dll', handle=handle)
    if not hasattr(dll, 'HdCyclesSetPrimOverrides'):
        if 'dll' not in _warned:
            _warned.add('dll')
            om.MGlobal.displayWarning('Cycles: this hdCycles.dll has no light and object '
                                      'settings, update maCycles')
        return None
    dll.HdCyclesSetPrimOverrides.argtypes = [ctypes.c_char_p]
    dll.HdCyclesSetPrimOverrides.restype = ctypes.c_int
    return dll


def push(refresh=True):
    """Send changed settings now (before a final render, when a Cycles viewport starts)."""
    _sync.push(refresh)


def overrides():
    """The current overrides as a dict (tests)."""
    return json.loads(_sync.flush())


def startup():
    register_attributes()
    if not cmds.about(batch=True):
        cmds.callbacks(addCallback=_ae_content, hook='AETemplateCustomContent', owner='maCycles')
    _sync.start()


def shutdown():
    _sync.stop()
    if not cmds.about(batch=True):
        cmds.callbacks(clearCallbacks=True, hook='AETemplateCustomContent', owner='maCycles')
    # The delegate keeps the overrides; clear them, the plug-in may be loaded again.
    dll = delegate()
    if dll:
        dll.HdCyclesSetPrimOverrides(b'{}')
    _sync.pushed = None

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Cycles shader nodes as Maya nodes.

cycles_nodes.json (generated from the Cycles node registry by shader2maya.py) describes one Maya
node type per Cycles shader node: its attributes in Blender's order with Blender's labels,
menus, ranges, panels and defaults. This module registers the node types, their Attribute Editor
layouts and a "Cycles" section in the Hypershade and Node Editor create lists. The nodes compute
nothing in Maya: materials.py writes their networks as MaterialX documents that Cycles renders.
"""

import json
import math
import os

import maya.api.OpenMaya as om
import maya.OpenMaya as om1  # MFileIO is only in API 1
import maya.cmds as cmds
import maya.mel as mel

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cycles_nodes.json')
CLASSIFICATION = 'rendernode/cycles'
CALLBACK_OWNER = 'maCycles'

CLASSIFICATIONS = {
    'surface': CLASSIFICATION + '/shader/surface:shader/surface',
    'volume': CLASSIFICATION + '/shader/volume:shader/volume',
    'displacement': CLASSIFICATION + '/shader/displacement:shader/displacement',
    'utility': CLASSIFICATION + '/utility:utility/general',
}

# Maya ramp interpolations (MRampAttribute kNone, kLinear).
RAMP_CONSTANT = 0
RAMP_LINEAR = 1

_nodes = None
_types = {}


def nodes():
    """The Cycles node descriptions, [] when the generated data is missing."""
    global _nodes
    if _nodes is None:
        try:
            with open(DATA) as f:
                _nodes = json.load(f)['nodes']
        except (IOError, ValueError) as e:
            om.MGlobal.displayWarning('Cycles: no shader nodes (%s)' % e)
            _nodes = []
    return _nodes


def find(node_type):
    """Description of a Cycles Maya node type, None for other node types."""
    if not _types:
        _types.update((n['type'], n) for n in nodes())
    return _types.get(node_type)


def describe(node):
    """Description of a Cycles node, None for other nodes. Like find(), and the Script node's
    from its shader."""
    from . import script
    node_type = cmds.nodeType(node)
    return script.describe(node) if node_type == script.TYPE else find(node_type)


# Node types


class CyclesNode(om.MPxNode):
    """Base of the generated node types: attributes only, no computation."""
    data = None
    attrs = {}

    def postConstructor(self):
        # Default ramp keys for new nodes. Nodes read from files and copies get their own keys.
        if om1.MFileIO.isReadingFile():
            return
        for param in self.data['params']:
            if param['type'] == 'ramp':
                set_ramp_keys(om.MPlug(self.thisMObject(), self.attrs[param['attr']]),
                              param['ramp'])

    def compute(self, plug, data):
        return None


def set_ramp_keys(plug, ramp):
    entries = om.MRampAttribute(plug)
    keys = ramp['keys']
    value = (lambda v: om.MColor(v)) if ramp['color'] else float
    # A new ramp has one key at 0: it becomes the first key.
    first = entries.getEntries()[0]
    if len(first):
        entries.setPositionAtIndex(keys[0][0], first[0])
        entries.setValueAtIndex(value(keys[0][1]), first[0])
        entries.setInterpolationAtIndex(RAMP_LINEAR, first[0])
        keys = keys[1:]
    if keys:
        positions = om.MFloatArray([k[0] for k in keys])
        interps = om.MIntArray([RAMP_LINEAR] * len(keys))
        if ramp['color']:
            values = om.MColorArray([value(k[1]) for k in keys])
        else:
            values = om.MFloatArray([k[1] for k in keys])
        entries.addEntries(positions, values, interps)


def _numeric_limits(fn, param):
    r = param.get('range')
    if not r:
        return
    low, high, low_strict, high_strict = r
    if low_strict:
        fn.setMin(low)
    else:
        fn.setSoftMin(low)
    if high_strict:
        fn.setMax(high)
    else:
        fn.setSoftMax(high)


def _create_input(param):
    name = param['attr']
    kind = param['type']
    default = param.get('default')
    numeric = om.MFnNumericAttribute()
    if kind == 'float':
        attr = numeric.create(name, name, om.MFnNumericData.kFloat, default or 0.0)
        _numeric_limits(numeric, param)
        fn = numeric
    elif kind == 'int':
        attr = numeric.create(name, name, om.MFnNumericData.kInt, int(default or 0))
        _numeric_limits(numeric, param)
        fn = numeric
    elif kind == 'boolean':
        attr = numeric.create(name, name, om.MFnNumericData.kBoolean, bool(default))
        fn = numeric
    elif kind in ('color', 'closure'):
        attr = numeric.createColor(name, name)
        if default is not None:
            numeric.default = tuple(default)
        fn = numeric
    elif kind == 'vector':
        attr = numeric.createPoint(name, name)
        if default is not None:
            numeric.default = tuple(default)
        fn = numeric
    elif kind == 'point2':
        children = [numeric.create(name + c, name + c, om.MFnNumericData.kFloat, v)
                    for c, v in zip('XY', default or (0.0, 0.0))]
        attr = numeric.create(name, name, children[0], children[1])
        fn = numeric
    elif kind == 'string':
        typed = om.MFnTypedAttribute()
        attr = typed.create(name, name, om.MFnData.kString,
                            om.MFnStringData().create(default or ''))
        typed.usedAsFilename = bool(param.get('filename'))
        fn = typed
    elif kind == 'menu':
        enum = om.MFnEnumAttribute()
        tokens = [t for t, _ in param['menu']]
        attr = enum.create(name, name, tokens.index(default) if default in tokens else 0)
        for i, (_, label) in enumerate(param['menu']):
            enum.addField(label, i)
        fn = enum
    elif kind == 'ramp':
        if param['ramp']['color']:
            attr = om.MRampAttribute.createColorRamp(name, name)
        else:
            attr = om.MRampAttribute.createCurveRamp(name, name)
        fn = om.MFnAttribute(attr)
    else:
        raise ValueError('unknown attribute type %s' % kind)
    fn.keyable = kind not in ('string', 'ramp', 'closure')
    fn.connectable = param.get('linkable', True)
    fn.setNiceNameOverride(param['label'])
    return attr


def _create_output(output):
    name = output['attr']
    kind = output['type']
    if kind == 'string':
        fn = om.MFnTypedAttribute()
        attr = fn.create(name, name, om.MFnData.kString)
    else:
        fn = om.MFnNumericAttribute()
        if kind in ('color', 'closure'):
            attr = fn.createColor(name, name)
        elif kind == 'vector':
            attr = fn.createPoint(name, name)
        elif kind == 'int':
            attr = fn.create(name, name, om.MFnNumericData.kInt, 0)
        else:
            attr = fn.create(name, name, om.MFnNumericData.kFloat, 0.0)
    fn.writable = False
    fn.storable = False
    fn.setNiceNameOverride(output['label'])
    return attr


def _node_class(data):
    attrs = {}

    def initialize():
        inputs = []
        for param in data['params']:
            attrs[param['attr']] = _create_input(param)
            om.MPxNode.addAttribute(attrs[param['attr']])
            inputs.append(attrs[param['attr']])
        for output in data['outputs']:
            attrs[output['attr']] = _create_output(output)
            om.MPxNode.addAttribute(attrs[output['attr']])
            # Edits dirty the outputs, which brings them to the material (materials.py).
            for attr in inputs:
                om.MPxNode.attributeAffects(attr, attrs[output['attr']])

    cls = type(str(data['type']), (CyclesNode,), {'data': data, 'attrs': attrs})
    return cls, initialize


def register(plugin):
    """Register the node types with the plug-in (MFnPlugin)."""
    from . import vp2
    try:
        vp2.register()
    except Exception as e:  # Cycles renders without it, meshes may lack UVs.
        om.MGlobal.displayWarning('Cycles: no Viewport 2.0 shading for Cycles nodes: %s' % e)
    for data in nodes():
        cls, initialize = _node_class(data)
        try:
            plugin.registerNode(data['type'], om.MTypeId(data['id']), cls, initialize,
                                om.MPxNode.kDependNode,
                                CLASSIFICATIONS[data['kind']] + vp2.surface_classification(data) +
                                vp2.texture_classification(data))
        except RuntimeError as e:
            om.MGlobal.displayWarning('Cycles: cannot register %s: %s' % (data['type'], e))
            continue
        mel.eval('global proc AE%sTemplate(string $node) { python("import maCycles.nodes; '
                 'maCycles.nodes.ae_template(\\"" + $node + "\\")"); }' % data['type'])


def deregister(plugin):
    from . import vp2
    vp2.deregister()
    for data in nodes():
        try:
            plugin.deregisterNode(om.MTypeId(data['id']))
        except RuntimeError:
            pass


# Attribute Editor


def _mel_string(text):
    return '"%s"' % text.replace('\\', '\\\\').replace('"', '\\"')


def ae_template(node):
    """Attribute Editor layout of a Cycles node: Blender's order, panels and labels."""
    data = find(cmds.nodeType(node))
    controlling = {k for p in data['params'] for c in p.get('hidewhen', []) for k in c}
    lines = ['editorTemplate -beginScrollLayout;']

    def add(param):
        if param['type'] == 'ramp':
            lines.append('AEaddRampControl (%s + ".%s");' % (_mel_string(node), param['attr']))
            return
        command = ' "maCyclesAEDim"' if param['socket'] in controlling else ''
        lines.append('editorTemplate -label %s -annotation %s -addControl "%s"%s;' % (
            _mel_string(param['label']), _mel_string(param.get('help', '')), param['attr'],
            command))

    lines.append('editorTemplate -beginLayout %s -collapse 0;' % _mel_string(data['label']))
    for param in data['params']:
        if not param.get('panel'):
            add(param)
    lines.append('editorTemplate -endLayout;')
    for panel in data['panels']:
        params = [p for p in data['params'] if p.get('panel') == panel]
        if params:
            lines.append('editorTemplate -beginLayout %s -collapse 1;' % _mel_string(panel))
            for param in params:
                add(param)
            lines.append('editorTemplate -endLayout;')
    for output in data['outputs']:
        lines.append('editorTemplate -suppress "%s";' % output['attr'])
    lines += ['AEdependNodeTemplate %s;' % _mel_string(node),
              'editorTemplate -addExtraControls;',
              'editorTemplate -endScrollLayout;']
    mel.eval('\n'.join(lines))


def ae_dim(node):
    """Dim the controls that Blender hides for the current menu values."""
    data = find(cmds.nodeType(node))
    if not data:
        return
    by_socket = {p['socket']: p for p in data['params']}

    def token(socket):
        param = by_socket.get(socket)
        if not param or param['type'] != 'menu':
            return None
        return param['menu'][cmds.getAttr('%s.%s' % (node, param['attr']))][0]

    for param in data['params']:
        if param.get('hidewhen'):
            hidden = any(all(token(s) == t for s, t in c.items()) for c in param['hidewhen'])
            cmds.editorTemplate(dimControl=(node, param['attr'], hidden))


# Hypershade and Node Editor create lists


def _classification_callback(*_):
    return CLASSIFICATION


def _tree_lister_callback(lister, post_command, filter_string):
    filters = [f for f in (filter_string or '').split() if f]
    for data in nodes():
        classification = CLASSIFICATIONS[data['kind']]
        if filters and not any(f in classification for f in filters):
            continue
        flag = '-asShader' if data['kind'] != 'utility' else '-asUtility'
        command = 'createRenderNodeCB %s "%s" %s "%s"' % (
            flag, classification.split(':')[0], data['type'], post_command)
        path = '%s/%s' % (data['menu'], data['type'])
        cmds.nodeTreeLister(lister, edit=True, add=(path, 'render_cycles.png', command))
        cmds.nodeTreeLister(lister, edit=True, setDisplayName=(path, data['label']))
    from . import script
    if os.path.isfile(script.OSLC) and (
            not filters or any(f in script.CLASSIFICATION for f in filters)):
        path = '%s/%s' % (script.MENU, script.TYPE)
        command = 'createRenderNodeCB -asUtility "" %s "%s"' % (script.TYPE, post_command)
        cmds.nodeTreeLister(lister, edit=True, add=(path, 'render_cycles.png', command))
        cmds.nodeTreeLister(lister, edit=True, setDisplayName=(path, script.LABEL))


def startup():
    mel.eval('global proc maCyclesAEDim(string $node) { python("import maCycles.nodes; '
             'maCycles.nodes.ae_dim(\\"" + $node + "\\")"); }')
    if nodes():
        cmds.callbacks(addCallback=_classification_callback, hook='renderNodeClassification',
                       owner=CALLBACK_OWNER)
        cmds.callbacks(addCallback=_tree_lister_callback,
                       hook='buildRenderNodeTreeListerContent', owner=CALLBACK_OWNER)
        # Hypershade panels that are open already list the nodes after a refresh.
        mel.eval('if (`exists refreshCreateNodeUI`) refreshCreateNodeUI();')


def shutdown():
    cmds.callbacks(clearAllCallbacks=True, owner=CALLBACK_OWNER)

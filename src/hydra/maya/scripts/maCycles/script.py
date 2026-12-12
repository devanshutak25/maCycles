# SPDX-FileCopyrightText: 2026 Devanshu Tak
#
# SPDX-License-Identifier: Apache-2.0

"""The Cycles Script node (cyclesScript): an OSL shader file, like Blender's Script node.

"Load Shader" reads the shader in "filepath" (.osl is compiled with the oslc installed with
Cycles, .oso is read as is) and gives the node an attribute per shader parameter: its inputs under
their OSL names, its outputs as out<Name> (the first closure, else the first color, is outColor).
The "signature" attribute keeps that description, in the format of cycles_nodes.json, so
materials.py writes the node like the generated ones. From Python: maCycles.script.load(node).
"""

import hashlib
import json
import os
import re
import subprocess
import tempfile

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel

from . import nodes

TYPE = 'cyclesScript'
LABEL = 'Script'
MENU = 'Cycles'
CLASSIFICATION = nodes.CLASSIFICATIONS['utility']
# Like the generated nodes (shader2maya.py).
NODE_ID = 0x40000 + int(hashlib.md5(b'script').hexdigest(), 16) % 0x40000

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OSLC = os.path.join(ROOT, 'bin', 'oslc.exe' if os.name == 'nt' else 'oslc')

FILE = {'attr': 'filepath', 'socket': 'filepath', 'label': 'Shader File', 'type': 'string',
        'mtlx': 'string', 'filename': True, 'linkable': False}
OUT_COLOR = {'attr': 'outColor', 'label': 'Out Color', 'type': 'color'}

# OSL type -> (attribute type, MaterialX type). Others (matrix, arrays, structs) are skipped,
# like Cycles does.
OSL_TYPES = {
    'float': ('float', 'float'),
    'int': ('int', 'integer'),
    'string': ('string', 'string'),
    'color': ('color', 'color3'),
    'point': ('vector', 'vector3'),
    'vector': ('vector', 'vector3'),
    'normal': ('vector', 'vector3'),
    'closure color': ('closure', 'BSDF'),
}


# Shader files


def oso_text(path):
    """Bytecode of an .oso file, or of an .osl file compiled with oslc."""
    if not os.path.isfile(path):
        raise RuntimeError('Shader file not found: %s' % path)
    if path.lower().endswith('.oso'):
        with open(path) as f:
            return f.read()
    if not os.path.isfile(OSLC):
        raise RuntimeError('This Cycles build has no OSL compiler: %s' % OSLC)
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'shader.oso')
        proc = subprocess.run(
            [OSLC, '-q', '-I' + os.path.join(ROOT, 'shader'), '-o', out, path],
            capture_output=True, text=True, errors='replace', stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if proc.returncode != 0 or not os.path.isfile(out):
            raise RuntimeError('oslc failed for %s:\n%s' % (path, proc.stderr or proc.stdout))
        with open(out) as f:
            return f.read()


def _values(text):
    """Default values of an .oso parameter: numbers or quoted strings."""
    return [v[1:-1] if v.startswith('"') else v
            for v in re.findall(r'"(?:[^"\\]|\\.)*"|\S+', text)]


def parse_oso(text):
    """Shader name and parameters (name, type, default, output, metadata) of OSL bytecode."""
    shader = None
    params = []
    for line in text.splitlines():
        words = line.split()
        if shader is None and len(words) >= 2 and words[0] in (
                'shader', 'surface', 'displacement', 'volume', 'light'):
            shader = words[1]
            continue
        fields = line.split('\t')
        if len(fields) < 3 or fields[0] not in ('param', 'oparam'):
            continue
        kind, osl_type, name = fields[0], fields[1], fields[2]
        rest = [f for f in fields[3:] if f]
        default = rest[0] if rest and not rest[0].startswith('%') else ''
        hints = ' '.join(f for f in rest if f.startswith('%'))
        meta = {key: _values(value)[0] if _values(value) else ''
                for key, value in re.findall(
                    r'%meta\{[\w ]+,(\w+),((?:\"(?:[^\"\\]|\\.)*\"|[^}])*)\}', hints)}
        params.append({'name': name, 'type': osl_type, 'default': _values(default),
                       'output': kind == 'oparam', 'meta': meta})
    if shader is None:
        raise RuntimeError('Not OSL bytecode')
    return shader, params


def _range(meta):
    """[low, high, low strict, high strict] of the min and max metadata, None without both."""
    try:
        return [float(meta['min']), float(meta['max']), True, True]
    except (KeyError, ValueError):
        return None


def signature(text, reserved=()):
    """Description of the node of a shader from its bytecode, like a node in cycles_nodes.json.
    reserved: attribute names the node has anyway."""
    shader, osl_params = parse_oso(text)
    used = set(reserved)

    def unique(attr):
        base, i = attr, 1
        while attr in used:
            attr = '%s%d' % (base, i)
            i += 1
        used.add(attr)
        return attr

    params = []
    outputs = []
    for p in osl_params:
        if p['type'] not in OSL_TYPES:
            continue
        kind, mtlx = OSL_TYPES[p['type']]
        meta = p['meta']
        entry = {'socket': p['name'], 'label': meta.get('label') or p['name'], 'type': kind,
                 'mtlx': mtlx}
        if p['output']:
            outputs.append(entry)
            continue
        entry['attr'] = unique(p['name'])
        params.append(entry)
        default = p['default']
        if kind == 'string':
            entry['default'] = default[0] if default else ''
            entry['filename'] = meta.get('widget') == 'filename'
            entry['linkable'] = False
        elif kind in ('float', 'int'):
            entry['default'] = float(default[0]) if default else 0.0
            entry['range'] = _range(meta)
            if kind == 'int' and meta.get('widget') in ('checkBox', 'boolean'):
                entry['type'] = 'boolean'
        elif kind != 'closure':
            values = [float(v) for v in default] or [0.0]
            entry['default'] = (values * 3)[:3]

    main = next((o for o in outputs if o['type'] == 'closure'),
                next((o for o in outputs if o['type'] == 'color'), None))
    inputs = {p['socket'] for p in params}
    for output in outputs:
        name = output['socket']
        output['attr'] = 'outColor' if output is main else unique(
            'out' + name[:1].upper() + name[1:])
        # MaterialX names are unique among the inputs and outputs of a node definition.
        output['port'] = name + '_out' if name in inputs else name
    return {'shader': shader, 'params': params, 'outputs': outputs}


# Maya nodes


def describe(node):
    """Description of a Script node, like nodes.find() of the generated node types."""
    data = json.loads(cmds.getAttr(node + '.signature') or '{}')
    outputs = data.get('outputs', [])
    return {
        'name': 'script',
        'type': TYPE,
        'kind': 'surface' if any(o['type'] == 'closure' for o in outputs) else 'utility',
        'params': [FILE] + data.get('params', []),
        'outputs': outputs,
    }


def definition(name, data, terminal_type=None):
    """MaterialX node definition of a Script node, for its own document: as a material terminal
    with the terminal's type, like the variants of shader2maya.py."""
    if terminal_type:
        output = next((o for o in data['outputs'] if o['attr'] == 'outColor'), data['outputs'][0])
        outputs = [(output['port'], terminal_type)]
    else:
        outputs = [(o['port'], o['mtlx']) for o in data['outputs']]
    return (['<nodedef name="%s" node="cycles_script">' % name] +
            ['  <input name="%s" type="%s" />' % (p['socket'], p['mtlx'])
             for p in data['params']] +
            ['  <output name="%s" type="%s" />' % o for o in outputs] +
            ['</nodedef>'])


class ScriptNode(nodes.CyclesNode):
    data = {'params': []}

    def setDependentsDirty(self, plug, affected):
        # Dynamic attributes have no attributeAffects.
        if not om.MFnAttribute(plug.attribute()).writable:
            return
        obj = self.thisMObject()
        fn = om.MFnDependencyNode(obj)
        for i in range(fn.attributeCount()):
            attr = fn.attribute(i)
            output = om.MFnAttribute(attr)
            if output.writable or not output.parent.isNull() or not output.name.startswith('out'):
                continue
            out = om.MPlug(obj, attr)
            affected.append(out)
            if out.isCompound:
                for child in range(out.numChildren()):
                    affected.append(out.child(child))


def _initialize():
    # pylint: disable=protected-access
    om.MPxNode.addAttribute(nodes._create_input(FILE))
    typed = om.MFnTypedAttribute()
    attr = typed.create('signature', 'signature', om.MFnData.kString)
    typed.hidden = True
    om.MPxNode.addAttribute(attr)
    om.MPxNode.addAttribute(nodes._create_output(OUT_COLOR))


def load(node):
    """Read the shader file of a Script node and update its attributes. Parameters that stay with
    the same type keep their values and connections.
    shortcut: not undoable (the attributes are made with the API, like the generated nodes'), use
    an MPxCommand if undo is asked for."""
    path = cmds.getAttr(node + '.filepath') or ''
    if not path:
        raise RuntimeError('Set the shader file of %s first' % node)
    if not os.path.isabs(path):
        path = cmds.workspace(expandName=path)
    selection = om.MSelectionList()
    selection.add(node)
    fn = om.MFnDependencyNode(selection.getDependNode(0))
    old = describe(node)
    old_attrs = {e['attr']: e for e in old['params'][1:] + old['outputs']
                 if e['attr'] != 'outColor'}
    static = {om.MFnAttribute(fn.attribute(i)).name for i in range(fn.attributeCount())}
    data = signature(oso_text(path), static - set(old_attrs))
    new_attrs = {e['attr']: e for e in data['params'] + data['outputs']
                 if e['attr'] != 'outColor'}

    def same(attr):
        a, b = old_attrs.get(attr), new_attrs.get(attr)
        return bool(a and b) and a['type'] == b['type'] and ('port' in a) == ('port' in b) and \
            fn.hasAttribute(attr)

    for attr in old_attrs:
        if not same(attr) and fn.hasAttribute(attr):
            plug = fn.findPlug(attr, False)
            plug.isLocked = False
            fn.removeAttribute(plug.attribute())
    for attr, entry in new_attrs.items():
        if not same(attr):
            # pylint: disable=protected-access
            create = nodes._create_output if 'port' in entry else nodes._create_input
            fn.addAttribute(create(entry))
    fn.findPlug('signature', False).setString(json.dumps(data))
    from . import materials
    materials.refresh(node)
    return data


def load_button(node):
    """Load Shader button: errors go to the Script Editor."""
    try:
        data = load(node)
    except (OSError, RuntimeError, ValueError) as e:
        om.MGlobal.displayError('Cycles: %s' % e)
        return
    om.MGlobal.displayInfo('Cycles: %s: %d inputs, %d outputs of OSL shader %s' % (
        node, len(data['params']), len(data['outputs']), data['shader']))
    if not cmds.about(batch=True):
        mel.eval('if (`exists refreshEditorTemplates`) refreshEditorTemplates();')


def register(plugin):
    plugin.registerNode(TYPE, om.MTypeId(NODE_ID), ScriptNode, _initialize,
                        om.MPxNode.kDependNode, CLASSIFICATION)
    mel.eval('''
global proc AE%(type)sTemplate(string $node) {
  editorTemplate -beginScrollLayout;
  editorTemplate -beginLayout "%(label)s" -collapse 0;
  editorTemplate -label "Shader File" -annotation "OSL shader source (.osl) or bytecode (.oso)" -addControl "filepath";
  editorTemplate -callCustom "maCyclesScriptNew" "maCyclesScriptReplace" "signature";
  editorTemplate -endLayout;
  editorTemplate -suppress "outColor";
  AEdependNodeTemplate $node;
  editorTemplate -addExtraControls;
  editorTemplate -endScrollLayout;
}
global proc maCyclesScriptNew(string $plug) {
  button -label "Load Shader" -annotation "Read the shader file and update the attributes of the node: they are in Extra Attributes" maCyclesScriptLoad;
  maCyclesScriptReplace($plug);
}
global proc maCyclesScriptReplace(string $plug) {
  string $node = plugNode($plug);
  button -edit -command ("python(\\"import maCycles.script; maCycles.script.load_button('" + $node + "')\\")") maCyclesScriptLoad;
}
''' % {'type': TYPE, 'label': LABEL})


def deregister(plugin):
    plugin.deregisterNode(om.MTypeId(NODE_ID))

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Maya shading networks as MaterialX documents for Cycles.

mayaHydra reduces Maya shaders to UsdPreviewSurface, which loses most of standardSurface and
OpenPBR (subsurface, sheen, transmission, coat, ...) and every texture node but file. A surface
shader with a "renderDocument" string attribute is sent as the MaterialX document it holds
instead, which Cycles translates node by node. This module writes that document for the surface
shaders of the scene and keeps it up to date with their networks.

The attribute is dynamic, hidden and not saved with the scene: documents are written again when
a scene opens. Shaders without a translation keep mayaHydra's UsdPreviewSurface.
"""

import math
import os
import re
from xml.sax.saxutils import quoteattr

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import nodes, script
from .watcher import Watcher

DOC_ATTR = 'renderDocument'
SYNC_VAR = 'maCyclesMaterialSync'

STANDARD_SURFACE = [
    ('base', 'float'), ('base_color', 'color3'), ('diffuse_roughness', 'float'),
    ('metalness', 'float'), ('specular', 'float'), ('specular_color', 'color3'),
    ('specular_roughness', 'float'), ('specular_IOR', 'float'), ('specular_anisotropy', 'float'),
    ('specular_rotation', 'float'), ('transmission', 'float'), ('transmission_color', 'color3'),
    ('transmission_depth', 'float'), ('transmission_scatter', 'color3'),
    ('transmission_scatter_anisotropy', 'float'), ('transmission_dispersion', 'float'),
    ('transmission_extra_roughness', 'float'), ('subsurface', 'float'),
    ('subsurface_color', 'color3'), ('subsurface_radius', 'color3'), ('subsurface_scale', 'float'),
    ('subsurface_anisotropy', 'float'), ('sheen', 'float'), ('sheen_color', 'color3'),
    ('sheen_roughness', 'float'), ('coat', 'float'), ('coat_color', 'color3'),
    ('coat_roughness', 'float'), ('coat_anisotropy', 'float'), ('coat_rotation', 'float'),
    ('coat_IOR', 'float'), ('coat_normal', 'vector3'), ('coat_affect_color', 'float'),
    ('coat_affect_roughness', 'float'), ('thin_film_thickness', 'float'),
    ('thin_film_IOR', 'float'), ('emission', 'float'), ('emission_color', 'color3'),
    ('opacity', 'color3'), ('thin_walled', 'boolean'), ('normal', 'vector3'),
]

OPEN_PBR = [
    ('base_weight', 'float'), ('base_color', 'color3'), ('base_diffuse_roughness', 'float'),
    ('base_metalness', 'float'), ('specular_weight', 'float'), ('specular_color', 'color3'),
    ('specular_roughness', 'float'), ('specular_ior', 'float'),
    ('specular_roughness_anisotropy', 'float'), ('transmission_weight', 'float'),
    ('transmission_color', 'color3'), ('transmission_depth', 'float'),
    ('transmission_scatter', 'color3'), ('transmission_scatter_anisotropy', 'float'),
    ('transmission_dispersion_scale', 'float'), ('transmission_dispersion_abbe_number', 'float'),
    ('subsurface_weight', 'float'), ('subsurface_color', 'color3'), ('subsurface_radius', 'float'),
    ('subsurface_radius_scale', 'color3'), ('subsurface_scatter_anisotropy', 'float'),
    ('fuzz_weight', 'float'), ('fuzz_color', 'color3'), ('fuzz_roughness', 'float'),
    ('coat_weight', 'float'), ('coat_color', 'color3'), ('coat_roughness', 'float'),
    ('coat_roughness_anisotropy', 'float'), ('coat_ior', 'float'), ('coat_darkening', 'float'),
    ('thin_film_weight', 'float'), ('thin_film_thickness', 'float'), ('thin_film_ior', 'float'),
    ('emission_luminance', 'float'), ('emission_color', 'color3'), ('geometry_opacity', 'float'),
    ('geometry_thin_walled', 'boolean'), ('geometry_normal', 'vector3'),
    ('geometry_coat_normal', 'vector3'),
]

# Defaults of the shader inputs, for blending shaders that set different inputs.
SHADER_DEFAULTS = {
    'standard_surface': {
        'base': 0.8, 'base_color': (1.0, 1.0, 1.0), 'diffuse_roughness': 0.0, 'metalness': 0.0,
        'specular': 1.0, 'specular_color': (1.0, 1.0, 1.0), 'specular_roughness': 0.2,
        'specular_IOR': 1.5, 'specular_anisotropy': 0.0, 'specular_rotation': 0.0,
        'transmission': 0.0, 'transmission_color': (1.0, 1.0, 1.0), 'transmission_depth': 0.0,
        'transmission_scatter': (0.0, 0.0, 0.0), 'transmission_scatter_anisotropy': 0.0,
        'transmission_dispersion': 0.0, 'transmission_extra_roughness': 0.0, 'subsurface': 0.0,
        'subsurface_color': (1.0, 1.0, 1.0), 'subsurface_radius': (1.0, 1.0, 1.0),
        'subsurface_scale': 1.0, 'subsurface_anisotropy': 0.0, 'sheen': 0.0,
        'sheen_color': (1.0, 1.0, 1.0), 'sheen_roughness': 0.3, 'coat': 0.0,
        'coat_color': (1.0, 1.0, 1.0), 'coat_roughness': 0.1, 'coat_anisotropy': 0.0,
        'coat_rotation': 0.0, 'coat_IOR': 1.5, 'coat_affect_color': 0.0,
        'coat_affect_roughness': 0.0, 'thin_film_thickness': 0.0, 'thin_film_IOR': 1.5,
        'emission': 0.0, 'emission_color': (1.0, 1.0, 1.0), 'opacity': (1.0, 1.0, 1.0),
        'thin_walled': False,
    },
    'open_pbr_surface': {
        'base_weight': 1.0, 'base_color': (0.8, 0.8, 0.8), 'base_diffuse_roughness': 0.0,
        'base_metalness': 0.0, 'specular_weight': 1.0, 'specular_color': (1.0, 1.0, 1.0),
        'specular_roughness': 0.3, 'specular_ior': 1.5, 'specular_roughness_anisotropy': 0.0,
        'transmission_weight': 0.0, 'transmission_color': (1.0, 1.0, 1.0),
        'transmission_depth': 0.0, 'transmission_scatter': (0.0, 0.0, 0.0),
        'transmission_scatter_anisotropy': 0.0, 'transmission_dispersion_scale': 0.0,
        'transmission_dispersion_abbe_number': 20.0, 'subsurface_weight': 0.0,
        'subsurface_color': (0.8, 0.8, 0.8), 'subsurface_radius': 1.0,
        'subsurface_radius_scale': (1.0, 0.5, 0.25), 'subsurface_scatter_anisotropy': 0.0,
        'fuzz_weight': 0.0, 'fuzz_color': (1.0, 1.0, 1.0), 'fuzz_roughness': 0.5,
        'coat_weight': 0.0, 'coat_color': (1.0, 1.0, 1.0), 'coat_roughness': 0.0,
        'coat_roughness_anisotropy': 0.0, 'coat_ior': 1.6, 'coat_darkening': 1.0,
        'thin_film_weight': 0.0, 'thin_film_thickness': 0.5, 'thin_film_ior': 1.4,
        'emission_luminance': 0.0, 'emission_color': (1.0, 1.0, 1.0), 'geometry_opacity': 1.0,
        'geometry_thin_walled': False,
    },
}

# Maya attributes of normal inputs, which are only used when connected (Maya's unconnected
# normalCamera is not a normal).
NORMAL_ATTRS = {
    'normal': 'normalCamera',
    'geometry_normal': 'normalCamera',
    'coat_normal': 'coatNormal',
    'geometry_coat_normal': 'geometryCoatNormal',
}

LEGACY = ('lambert', 'blinn', 'phong', 'phongE', 'anisotropic')
SURFACES = {'standardSurface', 'aiStandardSurface', 'openPBRSurface', 'surfaceShader', 'aiFlat',
            'aiMixShader', 'aiLayerShader', 'layeredShader', 'aiStandardHair'} | set(LEGACY)

# Nodes whose values change with the time: documents hold the values of the current frame.
ANIMATION = ('time', 'animCurve', 'expression', 'animBlendNodeBase')

# Maya's luminance (luminance node, alphaIsLuminance, outAlpha of procedural textures).
MAYA_LUMINANCE = (0.3, 0.59, 0.11)

# Linear Rec.709 primaries (Cycles' scene linear without an OCIO config) from other linear
# color spaces, Bradford adapted to D65 like the ACES OCIO configs.
TO_REC709 = {
    'acescg': ((1.70505, -0.62179, -0.08326), (-0.13026, 1.14080, -0.01055),
               (-0.02400, -0.12897, 1.15297)),
    'aces': ((2.52169, -1.13413, -0.38756), (-0.27648, 2.37260, -0.09612),
             (-0.01538, -0.15298, 1.16835)),
    'rec2020': ((1.66049, -0.58764, -0.07285), (-0.12455, 1.13290, -0.00835),
                (-0.01815, -0.10058, 1.11873)),
    'p3': ((1.22494, -0.22494, 0.0), (-0.04206, 1.04206, 0.0), (-0.01964, -0.07864, 1.09828)),
}
# Color attributes that are not colors to convert between color spaces.
NOT_COLORS = {'opacity', 'transparency', 'outTransparency', 'subsurfaceRadius',
              'subsurfaceRadiusScale', 'aiTransparency'}


def space_kind(name):
    """Kind of a Maya (OCIO) color space name: 'raw', 'srgb' (sRGB encoded Rec.709),
    'rec709' (linear) or a key of TO_REC709, '' for other color spaces."""
    name = (name or '').lower()
    if 'raw' in name or name in ('data', 'utility - raw', 'non-color'):
        return 'raw'
    if 'acescg' in name or 'ap1' in name and 'linear' in name or name == 'lin_ap1':
        return 'acescg' if 'encoded' not in name else ''
    if 'aces2065' in name or name == 'lin_ap0':
        return 'aces'
    linear = 'linear' in name or name.startswith('lin_')
    if 'rec.2020' in name or 'rec2020' in name:
        return 'rec2020' if linear else ''
    if 'p3' in name:
        return 'p3' if linear and 'd65' in name else ''
    if '709' in name or 'srgb' in name:
        if linear:
            return 'rec709'
        if 'srgb' in name and 'ap1' not in name and 'p3' not in name:
            return 'srgb'
    return ''


def rendering_matrix():
    """Matrix from Maya's rendering space to Cycles' scene linear, None for none.

    Cycles uses the OCIO config of $OCIO when it is set (its scene linear role is then taken to
    be Maya's rendering space), else linear Rec.709.
    """
    if os.environ.get('OCIO') or not cmds.colorManagementPrefs(query=True, cmEnabled=True):
        return None
    return TO_REC709.get(space_kind(cmds.colorManagementPrefs(query=True,
                                                              renderingSpaceName=True)))


def colorspace(name):
    """MaterialX color space of a Maya input color space ('' lets Cycles decide), and the
    matrix to apply to colors read as raw for linear color spaces Cycles has no name for."""
    if not cmds.colorManagementPrefs(query=True, cmEnabled=True):
        return 'raw', None  # Maya uses the file's values.
    if os.environ.get('OCIO'):
        return name or '', None  # Cycles looks the name up in the same OCIO config.
    kind = space_kind(name)
    if kind in TO_REC709:
        return 'raw', TO_REC709[kind]
    return {'raw': 'raw', 'srgb': 'srgb_texture', 'rec709': 'lin_rec709'}.get(kind, ''), None


def _convert(matrix, color):
    return tuple(max(0.0, sum(m * c for m, c in zip(row, color))) for row in matrix)


class Ref(object):
    """Output of a MaterialX node of the document: the node, and the output of nodes with
    several outputs (Cycles nodes name all their outputs)."""
    __slots__ = ('name', 'type', 'output')

    def __init__(self, name, type, output=None):
        self.name = name
        self.type = type
        self.output = output


def _fmt(type, value):
    if type == 'boolean':
        return 'true' if value else 'false'
    if type == 'integer':
        return str(int(value))
    if type in ('float',):
        return '%.6g' % value
    if type in ('color3', 'vector3', 'vector2', 'color4', 'vector4', 'floatarray'):
        return ', '.join('%.6g' % v for v in value)
    return str(value)


# Cycles nodes: MaterialX type of the node element for its use as material terminal.
CYCLES_TERMINALS = {'surface': 'surfaceshader', 'volume': 'volumeshader',
                    'displacement': 'displacementshader'}
# RAMP_TABLE_SIZE in Cycles, the size Blender bakes color ramps and curves to.
RAMP_TABLE_SIZE = 256


def is_cycles_shader(node):
    data = nodes.describe(node)
    return bool(data) and data['kind'] in ('surface', 'volume')


class Document(object):
    """MaterialX document of a Maya surface shader: the shader nodes, and the texture nodes in
    one node graph."""

    def __init__(self, shader):
        self.shader = shader
        self.graph = []
        self.shaders = []
        self.elements = {}  # shader Ref -> (category, inputs)
        self.definitions = {}
        self.names = set()
        self.cache = {}
        self.visiting = set()
        self.unsupported = set()
        self.matrix = rendering_matrix()

    # Document

    def unique(self, base):
        name = re.sub(r'[^A-Za-z0-9_]', '_', base)
        if not name or not (name[0].isalpha() or name[0] == '_'):
            name = 'n_' + name
        unique = name
        i = 1
        while unique in self.names:
            unique = '%s_%d' % (name, i)
            i += 1
        self.names.add(unique)
        return unique

    def node(self, category, type, inputs, base, shader=False):
        ref = Ref(self.unique(base), type)
        (self.shaders if shader else self.graph).append((category, ref, inputs))
        if shader:
            self.elements[ref] = (category, inputs)
        return ref

    def xml(self):
        surface = self.surface(self.shader)
        if surface is None:
            return ''
        terminals = [('surfaceshader', surface)] + self.cycles_terminals()
        displacement = self.displacement()
        if displacement is not None:
            terminals.append(('displacementshader', displacement))
        # Without the shaders that only blends use.
        used = [ref for _, ref in terminals]
        self.shaders = [s for s in self.shaders if s[1] in used]
        material = self.unique('M_' + self.shader)
        graph_name = self.unique('NG_' + self.shader)
        shader_names = {ref.name for _, ref, _ in self.shaders}
        outputs = {}

        def element(category, ref, inputs, in_graph):
            definition = ' nodedef="cycles_script__%s"' % ref.name \
                if ref.name in self.definitions else ''
            lines = ['<%s name=%s type=%s%s>' % (category, quoteattr(ref.name),
                                                 quoteattr(ref.type), definition)]
            for item in inputs:
                name, type, value = item[:3]
                attrs = 'name=%s type=%s' % (quoteattr(name), quoteattr(type))
                if isinstance(value, Ref):
                    if in_graph or value.name in shader_names:
                        attrs += ' nodename=%s' % quoteattr(value.name)
                        if value.output:
                            attrs += ' output=%s' % quoteattr(value.output)
                    else:
                        key = (value.name, value.output)
                        output = outputs.setdefault(key, (
                            'out_' + value.name + ('_' + value.output if value.output else ''),
                            value.type))
                        attrs += ' nodegraph=%s output=%s' % (quoteattr(graph_name),
                                                             quoteattr(output[0]))
                else:
                    attrs += ' value=%s' % quoteattr(_fmt(type, value))
                if len(item) > 3 and item[3]:
                    attrs += ' colorspace=%s' % quoteattr(item[3])
                lines.append('  <input %s />' % attrs)
            lines.append('</%s>' % category)
            return lines

        body = []
        for category, ref, inputs in self.shaders:
            body += element(category, ref, inputs, False)
        graph = []
        for category, ref, inputs in self.graph:
            graph += ['  ' + line for line in element(category, ref, inputs, True)]
        if outputs:
            graph = ['<nodegraph name=%s>' % quoteattr(graph_name)] + graph
            for (node, node_output), (output, type) in sorted(
                    outputs.items(), key=lambda item: item[1][0]):
                graph.append('  <output name=%s type=%s nodename=%s%s />' % (
                    quoteattr(output), quoteattr(type), quoteattr(node),
                    ' output=%s' % quoteattr(node_output) if node_output else ''))
            graph.append('</nodegraph>')
        else:
            graph = []
        definitions = [line for lines in self.definitions.values() for line in lines]
        lines = ['<?xml version="1.0"?>', '<materialx version="1.38">'] + definitions + graph + \
            body + [
            '<surfacematerial name=%s type="material">' % quoteattr(material)]
        lines += ['  <input name=%s type=%s nodename=%s />' % (
            quoteattr(type), quoteattr(type), quoteattr(ref.name)) for type, ref in terminals]
        lines += ['</surfacematerial>', '</materialx>']
        return '\n'.join(lines) + '\n'

    # Maya values and connections

    def source(self, node, attr):
        src = cmds.listConnections('%s.%s' % (node, attr), source=True, destination=False,
                                   plugs=True, skipConversionNodes=True)
        return src[0].split('.', 1) if src else None

    def value(self, node, attr, type):
        value = cmds.getAttr('%s.%s' % (node, attr))
        if isinstance(value, list):
            value = value[0]
        if type in ('color3', 'vector3', 'vector2'):
            size = 2 if type == 'vector2' else 3
            value = tuple(value) if isinstance(value, tuple) else (value,) * size
            value = tuple(float(v) for v in value[:size])
            if type == 'color3' and self.matrix and self.is_color(node, attr):
                value = _convert(self.matrix, value)
            return value
        if isinstance(value, tuple):
            value = value[0]
        if type == 'boolean':
            return bool(value)
        if type == 'integer':
            return int(value)
        return float(value)

    @staticmethod
    def is_color(node, attr):
        """Whether an attribute holds a color in Maya's rendering space."""
        plug = _plug(node, attr)
        fn = om.MFnAttribute(plug.attribute())
        return fn.usedAsColor and fn.name not in NOT_COLORS

    @staticmethod
    def children(node, attr):
        """Child attributes of a compound attribute, also of array elements ("a[1].color")."""
        plug = _plug(node, attr)
        if not plug.isCompound:
            return []
        return [plug.child(i).name().split('.', 1)[1] for i in range(plug.numChildren())]

    def input(self, node, attr, type):
        """Value of a Maya attribute for a MaterialX input: the translated network connected to
        it, else its value."""
        ref = self.connected(node, attr, type)
        if ref is not None:
            return ref
        if type in ('color3', 'vector3', 'vector2'):
            # Components connected one by one, like a color from three file outAlpha
            children = self.children(node, attr)
            if len(children) == (2 if type == 'vector2' else 3) and any(
                    self.source(node, c) for c in children):
                parts = [self.input(node, c, 'float') for c in children]
                return self.node('combine%d' % len(children), type,
                                 [('in%d' % (i + 1), 'float', p) for i, p in enumerate(parts)],
                                 node + '_' + attr)
        return self.value(node, attr, type)

    def connected(self, node, attr, type):
        src = self.source(node, attr)
        if not src:
            return None
        ref = self.output(*src)
        return self.cast(ref, type) if ref is not None else None

    def output(self, node, attr):
        """Translated output of a Maya node, None if it has none."""
        key = (node, attr)
        if key in self.cache:
            return self.cache[key]
        if key in self.visiting:
            return None
        self.visiting.add(key)
        try:
            ref = self._output(node, attr)
        finally:
            self.visiting.discard(key)
        self.cache[key] = ref
        return ref

    def _output(self, node, attr):
        node_type = cmds.nodeType(node)
        if node_type in SURFACES:
            return self.surface(node)
        cycles = nodes.describe(node)
        if cycles:
            ref = self.cycles_output(node, cycles, attr)
            if ref is not None:
                return ref
        translate = TEXTURES.get(node_type)
        if translate:
            ref = translate(self, node, attr)
            if ref is not None:
                return ref
        # A component of a translated output, like outColorR
        parent = cmds.attributeQuery(attr, node=node, listParent=True)
        if parent:
            ref = self.output(node, parent[0])
            if ref is not None and ref.type in ('color3', 'vector3', 'vector2', 'color4'):
                children = cmds.attributeQuery(parent[0], node=node, listChildren=True)
                return self.extract(ref, children.index(attr))
        elif not translate and not cycles and not cmds.ls(node, type=ANIMATION):
            self.unsupported.add(node_type)
        return None

    # Cycles nodes

    def cycles_output(self, node, data, attr):
        """Ref of an output attribute of a Cycles node, None for other attributes."""
        for output in data['outputs']:
            if output['attr'] == attr:
                element = self.cycles(node, data, None)
                return Ref(element.name, output['mtlx'], output['port']) if element else None
        return None

    def cycles(self, node, data, terminal):
        """MaterialX element of a Cycles node: in the node graph, or the shader of a material
        terminal (surface, volume, displacement), whose node definitions have other output types
        (shader2maya.py)."""
        key = (node, '#cycles', terminal)
        if key in self.cache:
            return self.cache[key]
        if terminal and data['name'] == 'script':
            # UsdImaging only takes terminals with a registered node definition: an Add Shader.
            closure = self.cycles_output(node, data, 'outColor')
            self.cache[key] = self.node('cycles_add_closure', CYCLES_TERMINALS[terminal],
                                        [('closure1', 'BSDF', closure)], 'SR_' + node, shader=True)
            return self.cache[key]
        if terminal:
            type = CYCLES_TERMINALS[terminal]
        elif len(data['outputs']) == 1:
            type = data['outputs'][0]['mtlx']
        else:
            type = 'multioutput'
        # Placeholder against cycles in the network, then the inputs (which can add nodes).
        self.cache[key] = None
        inputs = []
        sockets = set()
        for param in data['params']:
            value = self.cycles_input(node, param)
            if value is not None:
                inputs.append((param['socket'].replace('.', '_'), param['mtlx'], value))
                sockets.add(param['socket'])
        for socket, value in sorted(data.get('constants', {}).items()):
            if socket not in sockets:
                inputs.append((socket, 'float', value))
        if data['name'] == 'rgb_ramp':
            # Constant keys are not interpolated, like in Blender.
            plug = _plug(node, 'ramp')
            ramp = om.MRampAttribute(plug)
            interps = ramp.getEntries()[-1]
            inputs.append(('interpolate', 'boolean', any(i != 0 for i in interps)))
        ref = self.node('cycles_' + data['name'], type, inputs,
                        ('SR_' if terminal else '') + node, shader=bool(terminal))
        if data['name'] == 'script':
            self.definitions[ref.name] = script.definition('cycles_script__' + ref.name, data)
        self.cache[key] = ref
        return ref

    def cycles_input(self, node, param):
        """MaterialX value or connection of a Cycles node attribute, None for none."""
        attr = param['attr']
        kind = param['type']
        if kind == 'ramp':
            return self.cycles_ramp(node, param)
        if param.get('linkable', True):
            ref = self.connected(node, attr, param['mtlx'])
            if ref is not None:
                return ref
            if kind in ('color', 'vector'):
                # Components connected one by one
                ref = self.input(node, attr, param['mtlx'])
                if isinstance(ref, Ref):
                    return ref
        if kind == 'closure':
            return None
        if kind == 'menu':
            return param['menu'][cmds.getAttr('%s.%s' % (node, attr))][0]
        if kind == 'string':
            value = cmds.getAttr('%s.%s' % (node, attr)) or ''
            if param.get('filename') and value and not os.path.isabs(value):
                value = cmds.workspace(expandName=value)
            return value
        value = self.value(node, attr, param['mtlx'])
        if param.get('degrees'):
            value = tuple(math.radians(v) for v in value) if isinstance(value, tuple) else \
                math.radians(value)
        return value

    def cycles_ramp(self, node, param):
        """Table of a Color Ramp or curves node, sampled like Blender does. The channels of RGB
        and Vector Curves are separate Maya ramps, combined into one table (RGB Curves apply
        the combined curve "c" first)."""
        ramp = param['ramp']
        positions = [i / (RAMP_TABLE_SIZE - 1.0) for i in range(RAMP_TABLE_SIZE)]
        channel = ramp['channel']
        if channel is None:
            entries = om.MRampAttribute(_plug(node, param['attr']))
            if ramp['color']:
                return [v for c in map(entries.getValueAtPosition, positions)
                        for v in (c.r, c.g, c.b)]
            return [entries.getValueAtPosition(t) for t in positions]
        if channel not in ('r', 'x'):
            return None  # Written with the first channel.
        data = nodes.find(cmds.nodeType(node))
        channels = {p['ramp']['channel']: om.MRampAttribute(_plug(node, p['attr']))
                    for p in data['params'] if p.get('ramp') and p['socket'] == param['socket']}
        names = 'xyz' if channel == 'x' else 'rgb'
        combined = channels.get('c')
        table = []
        for t in positions:
            if combined is not None:
                t = combined.getValueAtPosition(t)
            values = [channels[c].getValueAtPosition(t) for c in names]
            if ramp.get('signed'):
                values = [v * 2.0 - 1.0 for v in values]
            table += values
        return table

    def cycles_terminals(self):
        """Volume shader of the shading group of a Cycles surface shader."""
        if not nodes.describe(self.shader):
            return []
        src = shading_group_source(self.shader, 'volumeShader')
        data = nodes.describe(src[0]) if src else None
        if data and data['kind'] in ('surface', 'volume'):
            return [('volumeshader', self.cycles(src[0], data, 'volume'))]
        return []

    # Conversions

    def cast(self, ref, type):
        if ref.type == type:
            return ref
        if 'surfaceshader' in (ref.type, type):
            return None
        if type == 'float':
            return self.extract(ref, 0)
        if ref.type == 'float' or {ref.type, type} <= {'color3', 'vector3'} or \
                (ref.type, type) in (('color4', 'color3'), ('vector2', 'vector3')):
            return self.node('convert', type, [('in', ref.type, ref)], ref.name + '_' + type)
        return None

    def extract(self, ref, index):
        """Component of a vector or color. MaterialX defines extract as a node graph with a
        switch (for 3 and 4 components), which Cycles does not translate: a dot product."""
        if ref.type in ('color4', 'vector4'):
            return self.node('extract', 'float', [('in', ref.type, ref),
                                                  ('index', 'integer', index)],
                             '%s_%d' % (ref.name, index))
        size = 2 if ref.type == 'vector2' else 3
        axis = tuple(1.0 if i == index else 0.0 for i in range(size))
        vector = 'vector2' if size == 2 else 'vector3'
        return self.node('dotproduct', 'float', [('in1', vector, self.cast(ref, vector)),
                                                 ('in2', vector, axis)],
                         '%s_%d' % (ref.name, index))

    def luminance(self, ref, weights=MAYA_LUMINANCE):
        """Luminance of a color3, Maya's by default. MaterialX's luminance node is a node graph
        with a switch, which Cycles does not translate."""
        if not isinstance(ref, Ref):
            return sum(w * c for w, c in zip(weights, ref))
        return self.node('dotproduct', 'float', [('in1', 'vector3', self.cast(ref, 'vector3')),
                                                 ('in2', 'vector3', weights)],
                         ref.name + '_luminance')

    def one_minus(self, value, type):
        if isinstance(value, Ref):
            return self.node('invert', type, [('in', type, value)], value.name + '_inv')
        if isinstance(value, tuple):
            return tuple(1.0 - v for v in value)
        return 1.0 - value

    def op(self, category, type, a, b, base):
        """Binary MaterialX operation (add, multiply, max, ...) of values or refs; a float b
        uses the "FA" node definitions."""
        a = self.cast(a, type) if isinstance(a, Ref) else a
        if isinstance(b, Ref):
            b = b if b.type == 'float' else self.cast(b, type)
            b_type = b.type
        else:
            b_type = 'float' if isinstance(b, (int, float)) else type
        if type != 'float' and isinstance(a, (int, float)):
            a = (float(a),) * (2 if type == 'vector2' else 3)
        return self.node(category, type, [('in1', type, a), ('in2', b_type, b)], base)

    def unary(self, category, type, value, base):
        return self.node(category, type, [('in', type, value)], base)

    def mix(self, bg, fg, fac, type, base):
        return self.node('mix', type, [('fg', type, fg), ('bg', type, bg), ('mix', 'float', fac)],
                         base)

    def transform(self, ref, matrix):
        """Color times a 3x3 matrix."""
        vector = self.cast(ref, 'vector3')
        rows = [self.node('dotproduct', 'float', [('in1', 'vector3', vector),
                                                  ('in2', 'vector3', row)],
                          '%s_m%d' % (ref.name, i)) for i, row in enumerate(matrix)]
        return self.node('combine3', 'color3', [('in%d' % (i + 1), 'float', r)
                                                for i, r in enumerate(rows)], ref.name + '_space')

    def texcoord(self, node, attr):
        """UVs connected to a texture, else the default ones."""
        return self.uv(node, attr) or self.node('texcoord', 'vector2', [('index', 'integer', 0)],
                                                node + '_texcoord')

    def interpolate(self, fac, interp, base, rising=True):
        """Shape a 0-1 factor like a Maya ramp interpolation. Bump and Spike curve away from the
        straight line on the side of the brighter key: rising is whether the next key is."""
        if interp == 'up':
            return self.op('multiply', 'float', fac, fac, base + '_up')
        if interp == 'down':
            inv = self.one_minus(fac, 'float')
            return self.one_minus(self.op('multiply', 'float', inv, inv, base + '_down'), 'float')
        if interp == 'smooth':
            # 0.5 - 0.5 cos(pi f)
            angle = self.op('multiply', 'float', fac, math.pi, base + '_angle')
            cos = self.unary('cos', 'float', angle, base + '_cos')
            scaled = self.op('multiply', 'float', cos, -0.5, base + '_scaled')
            return self.op('add', 'float', scaled, 0.5, base + '_smooth')
        if interp in ('bump', 'spike'):
            # sin(pi/2 f) towards a brighter key for Bump (darker for Spike), else 1 - cos(pi/2 f)
            angle = self.op('multiply', 'float', fac, math.pi * 0.5, base + '_angle')
            sin = self.unary('sin', 'float', angle, base + '_sin')
            cos = self.one_minus(self.unary('cos', 'float', angle, base + '_cos'), 'float')
            if interp == 'spike':
                rising = rising if isinstance(rising, Ref) else not rising
                sin, cos = (cos, sin) if isinstance(rising, Ref) else (sin, cos)
            if isinstance(rising, Ref):
                return self.node('ifgreater', 'float', [
                    ('value1', 'float', rising), ('value2', 'float', 0.0), ('in1', 'float', sin),
                    ('in2', 'float', cos)], base + '_curve')
            return sin if rising else cos
        return fac

    def channel_sum(self, value, type):
        if type == 'float':
            return value
        if isinstance(value, Ref):
            return self.node('dotproduct', 'float', [('in1', 'vector3', self.cast(value, 'vector3')),
                                                     ('in2', 'vector3', (1.0, 1.0, 1.0))],
                             value.name + '_sum')
        return sum(value)

    def ramp(self, t, entries, type, base):
        """Maya ramp of (position, value, interpolation) entries at position t, interpolations
        'none', 'linear', 'up', 'down', 'smooth' or 'bump' (of the entry below a position)."""
        entries = sorted(entries, key=lambda e: e[0])
        if not entries:
            return None
        entries_by_position = {p: v for p, v, _ in entries}
        result = entries[0][1]
        for (p0, _, interp), (p1, value, _) in zip(entries, entries[1:]):
            if interp == 'none' or p1 - p0 < 1e-6:
                fac = self.node('ifgreatereq', 'float', [
                    ('value1', 'float', t), ('value2', 'float', p1),
                    ('in1', 'float', 1.0), ('in2', 'float', 0.0)], base + '_step')
            else:
                fac = self.node('remap', 'float', [
                    ('in', 'float', t), ('inlow', 'float', p0), ('inhigh', 'float', p1),
                    ('outlow', 'float', 0.0), ('outhigh', 'float', 1.0)], base + '_fac')
                fac = self.node('clamp', 'float', [('in', 'float', fac), ('low', 'float', 0.0),
                                                   ('high', 'float', 1.0)], base + '_clamp')
                rising = True
                if interp in ('bump', 'spike'):
                    # Brighter by the sum of the channels
                    a = self.channel_sum(value, type)
                    b = self.channel_sum(entries_by_position[p0], type)
                    rising = self.op('subtract', 'float', a, b, base + '_rising') if isinstance(
                        a, Ref) or isinstance(b, Ref) else a > b
                fac = self.interpolate(fac, interp, base, rising)
            result = self.mix(result, value, fac, type, base)
        return result

    def uv(self, node, attr):
        """Texture coordinates connected to a texture, None for the default ones."""
        src = self.source(node, attr)
        return self.output(src[0], 'outUV') if src else None

    # Surface shaders

    def surface(self, node):
        key = (node, '#surface')
        if key in self.cache:
            return self.cache[key]
        node_type = cmds.nodeType(node)
        if node_type in ('standardSurface', 'aiStandardSurface'):
            ref = self.pbr(node, 'standard_surface', STANDARD_SURFACE)
        elif node_type == 'openPBRSurface':
            ref = self.pbr(node, 'open_pbr_surface', OPEN_PBR)
        elif node_type in LEGACY:
            ref = self.legacy(node, node_type)
        elif node_type in ('surfaceShader', 'aiFlat'):
            ref = self.unlit(node, node_type)
        elif node_type == 'aiMixShader':
            ref = self.mix_shader(node)
        elif node_type == 'aiLayerShader':
            ref = self.ai_layer_shader(node)
        elif node_type == 'layeredShader':
            ref = self.layered_shader(node)
        elif node_type == 'aiStandardHair':
            ref = self.hair(node)
        elif is_cycles_shader(node):
            ref = self.cycles(node, nodes.describe(node), 'surface')
        else:
            ref = None
        self.cache[key] = ref
        return ref

    def pbr(self, node, category, inputs):
        # MaterialX inputs are Maya's attributes in snake case (specular_IOR is specularIOR)
        attrs = {a.lower(): a for a in cmds.listAttr(node) or [] if '.' not in a}
        values = []
        for name, type in inputs:
            if type == 'vector3':
                attr = NORMAL_ATTRS.get(name)
                if attr and cmds.attributeQuery(attr, node=node, exists=True):
                    ref = self.connected(node, attr, type)
                    if ref is not None:
                        values.append((name, type, ref))
                continue
            attr = attrs.get(name.replace('_', '').lower())
            if attr:
                values.append((name, type, self.input(node, attr, type)))
        return self.node(category, 'surfaceshader', values, 'SR_' + node, shader=True)

    def legacy(self, node, node_type):
        """Lambert, Blinn and Phong as Standard Surface."""
        values = [
            ('base', 'float', self.input(node, 'diffuse', 'float')),
            ('base_color', 'color3', self.input(node, 'color', 'color3')),
            ('opacity', 'color3',
             self.one_minus(self.input(node, 'transparency', 'color3'), 'color3')),
        ]
        incandescence = self.input(node, 'incandescence', 'color3')
        if isinstance(incandescence, Ref) or max(incandescence) > 0.0:
            values += [('emission', 'float', 1.0), ('emission_color', 'color3', incandescence)]
        if node_type == 'lambert':
            values.append(('specular', 'float', 0.0))
        else:
            if node_type == 'blinn':
                roughness = self.input(node, 'eccentricity', 'float')
            elif node_type == 'phong':
                power = self.input(node, 'cosinePower', 'float')
                # Beckmann roughness of a Phong exponent
                if isinstance(power, Ref):
                    roughness = self.op('add', 'float', power, 2.0, node + '_power')
                    roughness = self.op('divide', 'float', 2.0, roughness, node + '_alpha')
                    roughness = self.unary('sqrt', 'float', roughness, node + '_roughness')
                else:
                    roughness = math.sqrt(2.0 / (power + 2.0))
            else:
                roughness = self.input(node, 'roughness', 'float')
            values += [
                ('specular', 'float', 1.0),
                ('specular_color', 'color3', self.input(node, 'specularColor', 'color3')),
                ('specular_roughness', 'float', roughness),
            ]
        normal = self.connected(node, 'normalCamera', 'vector3')
        if normal is not None:
            values.append(('normal', 'vector3', normal))
        return self.node('standard_surface', 'surfaceshader', values, 'SR_' + node, shader=True)

    def unlit(self, node, node_type):
        """Surface Shader and aiFlat: emission only."""
        color_attr = 'outColor' if node_type == 'surfaceShader' else 'color'
        values = [
            ('base', 'float', 0.0),
            ('specular', 'float', 0.0),
            ('emission', 'float', 1.0),
            ('emission_color', 'color3', self.input(node, color_attr, 'color3')),
        ]
        if node_type == 'surfaceShader':
            values.append(('opacity', 'color3',
                           self.one_minus(self.input(node, 'outTransparency', 'color3'),
                                          'color3')))
        return self.node('standard_surface', 'surfaceshader', values, 'SR_' + node, shader=True)

    def shader_input(self, node, attr):
        src = self.source(node, attr)
        return self.surface(src[0]) if src else None

    def mix_shaders(self, layers, node):
        """Surface shaders from the bottom up, each over the result by its (weight, shader)."""
        result = None
        for i, (weight, shader) in enumerate(layers):
            if shader is None:
                continue
            if result is None or _is(weight, 1.0):
                result = shader
            elif not _is(weight, 0.0):
                result = self.blend(result, shader, weight, 'SR_%s_%d' % (node, i))
        return result

    def blend(self, bg, fg, weight, base):
        """Two surface shaders blended by their inputs: UsdMtlx drops the connections between
        shaders, so MaterialX's mix of surface shaders does not reach Cycles. Shaders of other
        kinds: the one with the larger weight (mask weights: the top one)."""
        bg_category, bg_inputs = self.elements[bg]
        fg_category, fg_inputs = self.elements[fg]
        defaults = SHADER_DEFAULTS.get(fg_category)
        if bg_category != fg_category or defaults is None:
            # shortcut: pick a shader, until Cycles closures of each shader can be mixed.
            return fg if isinstance(weight, Ref) or weight >= 0.5 else bg
        bg_values = {item[0]: item for item in bg_inputs}
        fg_values = {item[0]: item for item in fg_inputs}
        inputs = []
        for name in [i[0] for i in bg_inputs] + [i[0] for i in fg_inputs if i[0] not in bg_values]:
            b, f = bg_values.get(name), fg_values.get(name)
            type = (b or f)[1]
            bv = b[2] if b else defaults.get(name)
            fv = f[2] if f else defaults.get(name)
            if bv is None or fv is None or type in ('vector3', 'boolean'):
                # Normals and switches: the top shader's.
                value = fv if fv is not None else bv
            elif not isinstance(bv, Ref) and not isinstance(fv, Ref) and bv == fv:
                value = bv
            elif not isinstance(weight, Ref) and not isinstance(bv, Ref) and \
                    not isinstance(fv, Ref):
                value = tuple(x + (y - x) * weight for x, y in zip(bv, fv)) \
                    if isinstance(bv, tuple) else bv + (fv - bv) * weight
            else:
                value = self.mix(bv, fv, weight, type, '%s_%s' % (base, name))
            inputs.append((name, type, value))
        return self.node(fg_category, 'surfaceshader', inputs, base, shader=True)

    def mix_shader(self, node):
        """aiMixShader: shader1 to shader2 by mix (its add mode blends too)."""
        return self.mix_shaders([(1.0, self.shader_input(node, 'shader1')),
                                 (self.input(node, 'mix', 'float'),
                                  self.shader_input(node, 'shader2'))], node)

    def ai_layer_shader(self, node):
        """aiLayerShader: input1 at the bottom, each enabled layer over it by its mix."""
        layers = []
        for i in range(1, 9):
            if cmds.getAttr('%s.enable%d' % (node, i)):
                layers.append((self.input(node, 'mix%d' % i, 'float') if layers else 1.0,
                               self.shader_input(node, 'input%d' % i)))
        return self.mix_shaders(layers, node)

    def layered_shader(self, node):
        """layeredShader: layer 0 on top, each layer over the ones below by its opacity (one
        minus the average of its transparency)."""
        layers = []
        for i in sorted(cmds.getAttr(node + '.inputs', multiIndices=True) or [], reverse=True):
            transparency = self.input(node, 'inputs[%d].transparency' % i, 'color3')
            if isinstance(transparency, Ref):
                weight = self.one_minus(self.luminance(transparency, (1 / 3.0,) * 3), 'float')
            else:
                weight = 1.0 - sum(transparency) / 3.0
            layers.append((weight, self.shader_input(node, 'inputs[%d].color' % i)))
        return self.mix_shaders(layers, node)

    def hair(self, node):
        """aiStandardHair as the Principled Hair BSDF (Chiang model, like Arnold's): melanin
        tinted by the base color, or the base color directly without melanin."""
        def lum(attr):
            return self.luminance(self.input(node, attr, 'color3'))
        color = self.op('multiply', 'color3', self.input(node, 'baseColor', 'color3'),
                        self.input(node, 'base', 'float'), node + '_color')
        melanin = self.input(node, 'melanin', 'float')
        inputs = [('model', 'string', 'Chiang')]
        if isinstance(melanin, Ref) or melanin > 0.0:
            inputs += [('parametrization', 'string', 'Melanin concentration'),
                       ('melanin', 'float', melanin),
                       ('melanin_redness', 'float', self.input(node, 'melaninRedness', 'float')),
                       ('random_color', 'float', self.input(node, 'melaninRandomize', 'float')),
                       ('tint', 'color3', color)]
        else:
            inputs += [('parametrization', 'string', 'Direct coloring'), ('color', 'color3', color)]
        shift = self.input(node, 'shift', 'float')
        inputs += [
            ('roughness', 'float', self.input(node, 'roughness', 'float')),
            ('radial_roughness', 'float', self.input(node, 'roughnessAzimuthal', 'float')),
            ('ior', 'float', self.input(node, 'ior', 'float')),
            ('offset', 'float', math.radians(shift) if not isinstance(shift, Ref) else
             self.op('multiply', 'float', shift, math.pi / 180.0, node + '_shift')),
            ('coat', 'float', 0.0),
            ('R', 'float', lum('specularTint')),
            ('TT', 'float', lum('transmissionTint')),
            ('TRT', 'float', lum('specular2Tint')),
        ]
        return self.node('cycles_principled_hair_bsdf', 'surfaceshader', inputs, 'SR_' + node,
                         shader=True)

    # Displacement

    def displacement(self):
        """Displacement of the shading group of the shader (a Maya displacementShader, or a
        texture connected directly), None for none. Maya displaces by value * scale along the
        normal, Arnold subtracts its zero value first."""
        src = shading_group_source(self.shader, 'displacementShader')
        if not src:
            return None
        node, attr = src
        ref = self._displacement(node, attr)
        method = _displacement_method(node)
        if ref is not None and method:
            for category, shader_ref, inputs in self.shaders:
                if shader_ref is ref:
                    inputs.append(('displacement_method', 'string', method))
        return ref

    def _displacement(self, node, attr):
        node_type = cmds.nodeType(node)
        data = nodes.find(node_type)
        if data:
            return self.cycles(node, data, 'displacement') if data['kind'] == 'displacement' \
                else None
        scale = 1.0
        space = 'object'
        if node_type == 'displacementShader':
            scale = self.input(node, 'scale', 'float')
            height = self.connected(node, 'displacement', 'float')
            vector = self.connected(node, 'vectorDisplacement', 'vector3')
            if height is None and vector is not None:
                space = ('world', 'object', 'tangent')[cmds.getAttr(node + '.vectorSpace')]
                if cmds.getAttr(node + '.vectorEncoding') == 1:
                    vector = self.op('subtract', 'vector3',
                                     self.op('multiply', 'vector3', vector, 2.0, node + '_x2'),
                                     1.0, node + '_signed')
                height = vector
            zero = cmds.getAttr(node + '.aiDisplacementZeroValue') if cmds.attributeQuery(
                'aiDisplacementZeroValue', node=node, exists=True) else 0.0
            if height is not None and height.type == 'float' and zero:
                height = self.op('subtract', 'float', height, zero, node + '_zero')
        else:
            height = self.output(node, attr)
            height = self.cast(height, 'float') if height is not None else None
        if height is None:
            return None
        # Native Cycles nodes: UsdMtlx/HdMtlx give MaterialX's displacement node the type of a
        # surface shader in the delegate's document.
        if height.type == 'float':
            return self.node('cycles_displacement', 'displacementshader', [
                ('height', 'float', height), ('midlevel', 'float', 0.0), ('scale', 'float', scale),
                ('space', 'string', 'object')], 'SR_' + node, shader=True)
        return self.node('cycles_vector_displacement', 'displacementshader', [
            ('vector', 'color3', self.cast(height, 'color3')), ('midlevel', 'float', 0.0),
            ('scale', 'float', scale), ('space', 'string', space)], 'SR_' + node, shader=True)


# Texture and utility nodes: (document, node, output attribute) -> Ref or None. Utility nodes
# without incoming connections are left to Maya, whose computed values the inputs then read.

def _is(value, constant):
    if isinstance(value, Ref):
        return False
    values = value if isinstance(value, tuple) else (value,)
    return all(abs(v - constant) < 1e-6 for v in values)


def _has_inputs(node):
    return bool(cmds.listConnections(node, source=True, destination=False))


def _const(doc, value, type, base):
    """Ref of a value or ref: translations return refs."""
    if isinstance(value, Ref) or value is None:
        return value
    return doc.node('constant', type, [('value', type, value)], base)


def _gain_offset(doc, ref, gain, offset, type, base):
    if gain is not None and not _is(gain, 1.0):
        ref = doc.op('multiply', type, ref, gain, base + '_gain')
    if offset is not None and not _is(offset, 0.0):
        ref = doc.op('add', type, ref, offset, base + '_offset')
    return ref


def _transparency(doc, alpha):
    return doc.one_minus(doc.cast(alpha, 'color3'), 'color3')


def _alpha_out(doc, node, attr, alpha):
    """outAlpha or outTransparency of a texture from its alpha, after alpha gain and offset."""
    alpha = _gain_offset(doc, alpha, doc.input(node, 'alphaGain', 'float'),
                         doc.input(node, 'alphaOffset', 'float'), 'float', node + '_alpha')
    return alpha if attr == 'outAlpha' else _transparency(doc, alpha)


TEXTURE_OUTPUTS = ('outColor', 'outAlpha', 'outTransparency')


def _texture2d(doc, node, attr, color):
    """Maya's color balance of a procedural texture: invert, color gain and offset, alpha the
    luminance."""
    if cmds.getAttr(node + '.invert'):
        color = doc.one_minus(color, 'color3')
    if attr == 'outColor':
        return _gain_offset(doc, color, doc.input(node, 'colorGain', 'color3'),
                            doc.input(node, 'colorOffset', 'color3'), 'color3', node)
    return _alpha_out(doc, node, attr, doc.luminance(color))


# Cycles names of the MaterialX color spaces colorspace() returns.
CYCLES_COLORSPACES = {'srgb_texture': '__builtin_srgb', 'lin_rec709': 'scene_linear',
                      'raw': 'data'}


def _image(doc, node, attr, path, space, uv, gain=None, offset=None):
    """Image texture through the native Cycles node, which keeps the colors of images with
    alpha unpremultiplied (channel packed) like Maya, and gives the alpha."""
    if attr not in TEXTURE_OUTPUTS:
        return None
    if path and not os.path.isabs(path):
        path = cmds.workspace(expandName=path)
    name, matrix = colorspace(space)
    inputs = [('filename', 'string', path or ''), ('alpha_type', 'string', 'channel_packed')]
    name = CYCLES_COLORSPACES.get(name, name) if not os.environ.get('OCIO') else name
    if name:
        inputs.append(('colorspace', 'string', name))
    if uv is not None:
        inputs.append(('vector', 'vector3', doc.cast(uv, 'vector3')))
    key = (node, '#image')
    if key not in doc.cache:
        doc.cache[key] = doc.node('cycles_image_texture', 'multioutput', inputs, node + '_image')
    image = doc.cache[key]
    if attr != 'outColor':
        alpha = Ref(image.name, 'float', 'alpha')
        if cmds.attributeQuery('alphaGain', node=node, exists=True):
            return _alpha_out(doc, node, attr, alpha)
        return alpha if attr == 'outAlpha' else _transparency(doc, alpha)
    ref = Ref(image.name, 'color3', 'color')
    if matrix:
        ref = doc.transform(ref, matrix)
    return _gain_offset(doc, ref, gain, offset, 'color3', node)


def _frame_path(node, pattern):
    """File of the current frame of an image sequence: "<f>" is the frame number, with the zeros
    of the file name set on the node."""
    frame = cmds.getAttr(node + '.frameExtension') + cmds.getAttr(node + '.frameOffset')
    head, tail = pattern.split('<f>', 1)
    name = re.escape(pattern).replace('<f>', r'(\d+)').replace('<UDIM>', r'\d+')
    match = re.fullmatch(name, cmds.getAttr(node + '.fileTextureName') or '')
    digits = [len(match.group(1)) if match else 4, 1, 2, 3, 4, 5, 6]
    paths = [head + str(frame).zfill(n) + tail for n in digits]
    return next((p for p in paths if os.path.isfile(p.replace('<UDIM>', '1001'))), paths[0])


def _file(doc, node, attr):
    if attr not in TEXTURE_OUTPUTS:
        return None
    # shortcut: Cycles reads "<UDIM>" tiles (Mari); ZBrush and Mudbox tiles (u<U>_v<V>) and
    # explicit tiles need the delegate to read them.
    tiled = cmds.getAttr(node + '.uvTilingMode')
    sequence = cmds.getAttr(node + '.useFrameExtension')
    path = cmds.getAttr(node + ('.computedFileTextureNamePattern' if tiled or sequence else
                                '.fileTextureName'))
    if sequence and path and '<f>' in path:
        path = _frame_path(node, path)
    if attr != 'outColor' and cmds.getAttr(node + '.alphaIsLuminance'):
        color = doc.output(node, 'outColor')
        return _alpha_out(doc, node, attr, doc.luminance(color)) if color is not None else None
    ref = _image(doc, node, attr, path, cmds.getAttr(node + '.colorSpace'),
                 doc.uv(node, 'uvCoord'), doc.input(node, 'colorGain', 'color3'),
                 doc.input(node, 'colorOffset', 'color3'))
    if ref is not None and attr == 'outColor' and cmds.getAttr(node + '.invert'):
        ref = doc.one_minus(ref, 'color3')
    return ref


def _ai_image(doc, node, attr):
    space = cmds.getAttr(node + '.colorSpace') if cmds.attributeQuery(
        'colorSpace', node=node, exists=True) else ''
    return _image(doc, node, attr, cmds.getAttr(node + '.filename'), space,
                  doc.uv(node, 'uvcoords'), doc.input(node, 'multiply', 'color3'),
                  doc.input(node, 'offset', 'color3'))


def _place2d(doc, node, attr):
    if attr != 'outUV':
        return None
    get = lambda name: cmds.getAttr('%s.%s' % (node, name))
    uv = doc.node('texcoord', 'vector2', [('index', 'integer', 0)], node + '_texcoord')
    selection = om.MSelectionList()
    selection.add(node + '.rotateUV')
    rotate = selection.getPlug(0).asMAngle().asDegrees()
    if rotate:
        # Around the center of the texture
        center = (0.5, 0.5)
        uv = doc.node('subtract', 'vector2', [('in1', 'vector2', uv), ('in2', 'vector2', center)],
                      node + '_center')
        # Maya rotates counterclockwise, MaterialX's rotate2d clockwise.
        uv = doc.node('rotate2d', 'vector2', [('in', 'vector2', uv), ('amount', 'float', -rotate)],
                      node + '_rotate')
        uv = doc.node('add', 'vector2', [('in1', 'vector2', uv), ('in2', 'vector2', center)],
                      node + '_uncenter')
    repeat = (get('repeatU'), get('repeatV'))
    if repeat != (1.0, 1.0):
        uv = doc.node('multiply', 'vector2', [('in1', 'vector2', uv), ('in2', 'vector2', repeat)],
                      node + '_repeat')
    offset = (get('offsetU'), get('offsetV'))
    if offset != (0.0, 0.0):
        uv = doc.node('add', 'vector2', [('in1', 'vector2', uv), ('in2', 'vector2', offset)],
                      node + '_offset')
    return uv


def _bump2d(doc, node, attr):
    if attr != 'outNormal':
        return None
    depth = doc.input(node, 'bumpDepth', 'float')
    interp = cmds.getAttr(node + '.bumpInterp')
    if interp == 0:
        height = doc.connected(node, 'bumpValue', 'float')
        if height is None:
            return None
        return doc.node('bump', 'vector3', [('height', 'float', height), ('scale', 'float', depth)],
                        node)
    # Tangent or object space normal maps: Maya reads the color of the texture connected to
    # bumpValue (usually its outAlpha).
    src = doc.source(node, 'bumpValue')
    color = doc.output(src[0], 'outColor') if src else None
    if color is None:
        return None
    return doc.node('normalmap', 'vector3', [
        ('in', 'vector3', doc.cast(color, 'vector3')),
        ('scale', 'float', depth),
        ('space', 'string', 'tangent' if interp == 1 else 'object'),
    ], node)


def _ai_bump2d(doc, node, attr):
    if attr != 'outValue':
        return None
    height = doc.connected(node, 'bumpMap', 'float')
    if height is None:
        return None
    inputs = [('height', 'float', height), ('scale', 'float', doc.input(node, 'bumpHeight',
                                                                         'float'))]
    normal = doc.connected(node, 'normal', 'vector3')
    if normal is not None:
        inputs.append(('normal', 'vector3', normal))
    return doc.node('bump', 'vector3', inputs, node)


def _ai_normal_map(doc, node, attr):
    if attr != 'outValue':
        return None
    color = doc.connected(node, 'input', 'vector3')
    if color is None:
        return None
    # shortcut: invertX/Y/Z and order are ignored, add them when normal maps of other conventions
    # need them.
    return doc.node('normalmap', 'vector3', [
        ('in', 'vector3', color),
        ('scale', 'float', doc.input(node, 'strength', 'float')),
        ('space', 'string', 'tangent' if cmds.getAttr(node + '.tangentSpace') else 'object'),
    ], node)


def _checker(doc, node, attr):
    if attr not in TEXTURE_OUTPUTS:
        return None
    # Maya's checker has 2 x 2 squares per UV tile, color1 at the UV origin.
    color1 = doc.input(node, 'color1', 'color3')
    color2 = doc.input(node, 'color2', 'color3')
    contrast = doc.input(node, 'contrast', 'float')
    if not _is(contrast, 1.0):
        # Both colors towards their average.
        average = doc.op('multiply', 'color3', doc.op('add', 'color3', color1, color2,
                                                      node + '_sum'), 0.5, node + '_average')
        color1 = doc.mix(average, color1, contrast, 'color3', node + '_color1')
        color2 = doc.mix(average, color2, contrast, 'color3', node + '_color2')
    # MaterialX's checkerboard has color2 at the UV origin.
    inputs = [('color1', 'color3', color2), ('color2', 'color3', color1),
              ('uvtiling', 'vector2', (2.0, 2.0))]
    uv = doc.uv(node, 'uvCoord')
    if uv is not None:
        inputs.append(('texcoord', 'vector2', uv))
    return _texture2d(doc, node, attr, doc.node('checkerboard', 'color3', inputs, node))


RAMP_INTERPOLATIONS = ('none', 'linear', 'up', 'down', 'smooth', 'bump', 'spike')


def _ramp(doc, node, attr):
    """Ramp texture. Types: V, U, Diagonal, Radial, Circular, Box, UV (product of the U and V
    ramps from the center), Four Corner, Tartan (average of the U and V ramps)."""
    if attr not in TEXTURE_OUTPUTS:
        return None
    # shortcut: noise, waves and the Four Corner type (as V) are not translated.
    interp = RAMP_INTERPOLATIONS[cmds.getAttr(node + '.interpolation')]
    entries = [(cmds.getAttr('%s.colorEntryList[%d].position' % (node, i)),
                doc.input(node, 'colorEntryList[%d].color' % i, 'color3'), interp)
               for i in cmds.getAttr(node + '.colorEntryList', multiIndices=True) or []]
    if not entries:
        return None
    # Maya wraps UVs into the texture.
    uv = doc.op('modulo', 'vector2', doc.texcoord(node, 'uvCoord'), 1.0, node + '_wrap')
    u, v = doc.extract(uv, 0), doc.extract(uv, 1)
    kind = cmds.getAttr(node + '.type')

    def centered(c, suffix):
        return doc.op('subtract', 'float', c, 0.5, node + suffix)

    def profile(t, suffix=''):
        return doc.ramp(t, entries, 'color3', node + suffix)

    if kind == 1:
        color = profile(u)
    elif kind == 2:
        color = profile(doc.op('multiply', 'float', doc.op('add', 'float', u, v, node + '_uv'),
                               0.5, node + '_diagonal'))
    elif kind == 3:
        angle = doc.node('atan2', 'float', [('in1', 'float', centered(v, '_dv')),
                                            ('in2', 'float', centered(u, '_du'))],
                         node + '_angle')
        t = doc.op('subtract', 'float', 0.75,
                   doc.op('multiply', 'float', angle, 0.5 / math.pi, node + '_turns'),
                   node + '_radial')
        color = profile(doc.op('modulo', 'float', t, 1.0, node + '_radial_wrap'))
    elif kind == 4:
        du, dv = centered(u, '_du'), centered(v, '_dv')
        distance = doc.unary('sqrt', 'float', doc.op(
            'add', 'float', doc.op('multiply', 'float', du, du, node + '_du2'),
            doc.op('multiply', 'float', dv, dv, node + '_dv2'), node + '_squared'),
            node + '_distance')
        color = profile(doc.op('multiply', 'float', distance, math.sqrt(2.0), node + '_circular'))
    elif kind in (5, 6, 8):
        tu = doc.unary('absval', 'float', doc.op('multiply', 'float', centered(u, '_du'), 2.0,
                                                 node + '_u2'), node + '_tu')
        tv = doc.unary('absval', 'float', doc.op('multiply', 'float', centered(v, '_dv'), 2.0,
                                                 node + '_v2'), node + '_tv')
        if kind == 5:
            color = profile(doc.op('max', 'float', tu, tv, node + '_box'))
        else:
            cu, cv = profile(tu, '_u'), profile(tv, '_v')
            if kind == 6:
                color = doc.op('multiply', 'color3', cu, cv, node + '_uvramp')
            else:
                color = doc.op('multiply', 'color3', doc.op('add', 'color3', cu, cv,
                                                            node + '_tartan'), 0.5,
                               node + '_tartan_average')
    else:
        color = profile(v)
    return _texture2d(doc, node, attr, _const(doc, color, 'color3', node + '_color'))


def _layered_texture(doc, node, attr):
    """layeredTexture: layer 0 on top, composited from the bottom layer over black."""
    if attr not in ('outColor', 'outAlpha'):
        return None
    color, alpha = (0.0, 0.0, 0.0), 0.0
    for i in sorted(cmds.getAttr(node + '.inputs', multiIndices=True) or [], reverse=True):
        layer = 'inputs[%d]' % i
        if not cmds.getAttr('%s.%s.isVisible' % (node, layer)):
            continue
        c = doc.input(node, layer + '.color', 'color3')
        a = doc.input(node, layer + '.alpha', 'float')
        mode = cmds.getAttr('%s.%s.blendMode' % (node, layer))
        base = '%s_%d' % (node, i)
        ca = doc.op('multiply', 'color3', c, a, base + '_ca')
        # Modes: None, Over, In, Out, Add, Subtract, Multiply, Difference, Lighten, Darken,
        # Saturate, Desaturate, Illuminate.
        if mode == 0:
            color, alpha = c, a
            continue
        if mode == 2:
            color, alpha = doc.op('multiply', 'color3', color, a, base), \
                doc.op('multiply', 'float', alpha, a, base + '_a')
            continue
        if mode == 3:
            inv = doc.one_minus(a, 'float')
            color, alpha = doc.op('multiply', 'color3', color, inv, base), \
                doc.op('multiply', 'float', alpha, inv, base + '_a')
            continue
        if mode == 1:
            color = doc.mix(color, c, a, 'color3', base)
        elif mode == 4:
            color = doc.op('add', 'color3', color, ca, base)
        elif mode == 5:
            color = doc.op('subtract', 'color3', color, ca, base)
        elif mode == 6:
            color = doc.op('multiply', 'color3', color, doc.mix((1.0, 1.0, 1.0), c, a, 'color3',
                                                                base + '_f'), base)
        elif mode in (7, 8, 9):
            other = doc.unary('absval', 'color3', doc.op('subtract', 'color3', c, color,
                                                         base + '_d'), base + '_abs') \
                if mode == 7 else doc.op('max' if mode == 8 else 'min', 'color3', c, color,
                                         base + '_m')
            color = doc.mix(color, other, a, 'color3', base)
        elif mode in (10, 11):
            factor = doc.op('add' if mode == 10 else 'subtract', 'color3', 1.0, ca, base + '_f')
            color = doc.op('multiply', 'color3', color, factor, base)
        else:
            twice = doc.op('multiply', 'color3', c, 2.0, base + '_2c')
            color = doc.op('multiply', 'color3', color, doc.mix((1.0, 1.0, 1.0), twice, a,
                                                                'color3', base + '_f'), base)
        alpha = doc.mix(alpha, 1.0, a, 'float', base + '_a')
    if attr == 'outColor':
        return _const(doc, color, 'color3', node)
    return _const(doc, alpha, 'float', node + '_alpha')


def _blend_colors(doc, node, attr):
    if attr != 'output' or not _has_inputs(node):
        return None
    # output = color1 * blender + color2 * (1 - blender)
    return doc.mix(doc.input(node, 'color2', 'color3'), doc.input(node, 'color1', 'color3'),
                   doc.input(node, 'blender', 'float'), 'color3', node)


def _reverse(doc, node, attr):
    if attr != 'output' or not _has_inputs(node):
        return None
    return _const(doc, doc.one_minus(doc.input(node, 'input', 'color3'), 'color3'), 'color3',
                  node)


def _multiply_divide(doc, node, attr):
    if attr != 'output' or not _has_inputs(node):
        return None
    operation = cmds.getAttr(node + '.operation')
    in1 = doc.input(node, 'input1', 'color3')
    if operation == 0:
        return _const(doc, in1, 'color3', node)
    category = {1: 'multiply', 2: 'divide', 3: 'power'}[operation]
    return doc.op(category, 'color3', in1, doc.input(node, 'input2', 'color3'), node)


def _plus_minus_average(doc, node, attr):
    arrays = {'output1D': ('input1D', 'float'), 'output2D': ('input2D', 'vector2'),
              'output3D': ('input3D', 'color3')}
    if attr not in arrays or not _has_inputs(node):
        return None
    array, type = arrays[attr]
    operation = cmds.getAttr(node + '.operation')
    indices = cmds.getAttr('%s.%s' % (node, array), multiIndices=True) or []
    if operation == 0 or not indices:
        return None  # Maya's value: 0
    values = [doc.input(node, '%s[%d]' % (array, i), type) for i in indices]
    result = values[0]
    for value in values[1:]:
        result = doc.op('subtract' if operation == 2 else 'add', type, result, value, node)
    if operation == 3:
        result = doc.op('divide', type, result, float(len(values)), node + '_average')
    return _const(doc, result, type, node)


def _clamp(doc, node, attr):
    if attr != 'output' or not _has_inputs(node):
        return None
    return doc.node('clamp', 'color3', [('in', 'color3', doc.input(node, 'input', 'color3')),
                                        ('low', 'color3', doc.input(node, 'min', 'color3')),
                                        ('high', 'color3', doc.input(node, 'max', 'color3'))],
                    node)


def _condition(doc, node, attr):
    if attr != 'outColor' or not _has_inputs(node):
        return None
    a = doc.input(node, 'firstTerm', 'float')
    b = doc.input(node, 'secondTerm', 'float')
    t = doc.input(node, 'colorIfTrue', 'color3')
    f = doc.input(node, 'colorIfFalse', 'color3')
    # Equal, Not Equal, Greater Than, Greater or Equal, Less Than, Less or Equal
    category, v1, v2, in1, in2 = (
        ('ifequal', a, b, t, f), ('ifequal', a, b, f, t), ('ifgreater', a, b, t, f),
        ('ifgreatereq', a, b, t, f), ('ifgreater', b, a, t, f),
        ('ifgreatereq', b, a, t, f))[cmds.getAttr(node + '.operation')]
    return doc.node(category, 'color3', [('value1', 'float', v1), ('value2', 'float', v2),
                                         ('in1', 'color3', in1), ('in2', 'color3', in2)], node)


def _set_range(doc, node, attr):
    if attr != 'outValue' or not _has_inputs(node):
        return None
    old_min = doc.input(node, 'oldMin', 'color3')
    old_max = doc.input(node, 'oldMax', 'color3')
    # Maya clamps the value to the old range.
    value = doc.node('clamp', 'color3', [('in', 'color3', doc.input(node, 'value', 'color3')),
                                         ('low', 'color3', old_min), ('high', 'color3', old_max)],
                     node + '_clamp')
    return doc.node('remap', 'color3', [
        ('in', 'color3', value), ('inlow', 'color3', old_min), ('inhigh', 'color3', old_max),
        ('outlow', 'color3', doc.input(node, 'min', 'color3')),
        ('outhigh', 'color3', doc.input(node, 'max', 'color3'))], node)


def _gamma_correct(doc, node, attr):
    if attr != 'outValue' or not _has_inputs(node):
        return None
    gamma = doc.input(node, 'gamma', 'color3')
    exponent = doc.op('divide', 'color3', (1.0, 1.0, 1.0), gamma, node + '_exponent') \
        if isinstance(gamma, Ref) else tuple(1.0 / g if g else 0.0 for g in gamma)
    return doc.op('power', 'color3', doc.input(node, 'value', 'color3'), exponent, node)


def _contrast(doc, node, attr):
    """contrast: bias as a gamma (bias^(1/g) = 0.5), then an S curve around 0.5 per channel."""
    if attr != 'outValue' or not _has_inputs(node):
        return None
    value = doc.input(node, 'value', 'color3')
    contrast = doc.input(node, 'contrast', 'color3')
    bias = doc.input(node, 'bias', 'color3')
    channels = []
    for i in range(3):
        base = '%s_%d' % (node, i)
        v, c, b = (doc.extract(x, i) if isinstance(x, Ref) else x[i]
                   for x in (value, contrast, bias))
        k = math.log(0.5) / math.log(min(max(b, 1e-6), 1 - 1e-6)) if not isinstance(b, Ref) \
            else doc.op('divide', 'float', math.log(0.5), doc.unary('ln', 'float', b,
                                                                     base + '_ln'), base + '_k')
        g = doc.op('power', 'float', v, k, base + '_bias')
        low = doc.op('multiply', 'float', doc.op('power', 'float', doc.op(
            'multiply', 'float', g, 2.0, base + '_2g'), c, base + '_lowc'), 0.5, base + '_low')
        high = doc.one_minus(doc.op('multiply', 'float', doc.op('power', 'float', doc.op(
            'multiply', 'float', doc.one_minus(g, 'float'), 2.0, base + '_2h'), c,
            base + '_highc'), 0.5, base + '_high'), 'float')
        channels.append(doc.node('ifgreater', 'float', [
            ('value1', 'float', 0.5), ('value2', 'float', g), ('in1', 'float', low),
            ('in2', 'float', high)], base))
    return doc.node('combine3', 'color3', [('in%d' % (i + 1), 'float', c)
                                           for i, c in enumerate(channels)], node)


def _luminance(doc, node, attr):
    if attr != 'outValue':
        return None
    value = doc.connected(node, 'value', 'color3')
    return doc.luminance(value) if value is not None else None


def _vector(doc, values, base):
    """color3 of three floats or refs."""
    if not any(isinstance(v, Ref) for v in values):
        return tuple(values)
    return doc.node('combine3', 'color3', [('in%d' % (i + 1), 'float', v)
                                           for i, v in enumerate(values)], base)


def _color_correct(doc, node, attr):
    """lookdevKit's colorCorrect: hue shift (degrees), saturation and value gains, color gain,
    offset and gamma, clamp."""
    if attr != 'outColor' or not _has_inputs(node):
        return None
    # shortcut: un/premultiplying by the alpha is not translated.
    color = doc.input(node, 'inColor', 'color3')
    hue, sat, val = (doc.input(node, a, 'float') for a in ('hueShift', 'satGain', 'valGain'))
    if not (_is(hue, 0.0) and _is(sat, 1.0) and _is(val, 1.0)):
        hsv = doc.unary('rgbtohsv', 'color3', color, node + '_hsv')
        hsv = doc.op('multiply', 'color3', hsv, _vector(doc, (1.0, sat, val), node + '_sv'),
                     node + '_gains')
        turns = hue / 360.0 if not isinstance(hue, Ref) else doc.op(
            'multiply', 'float', hue, 1.0 / 360.0, node + '_turns')
        hsv = doc.op('add', 'color3', hsv, _vector(doc, (turns, 0.0, 0.0), node + '_h'),
                     node + '_shift')
        color = doc.unary('hsvtorgb', 'color3', hsv, node + '_rgb')
    color = _gain_offset(doc, color, doc.input(node, 'colGain', 'color3'),
                         doc.input(node, 'colOffset', 'color3'), 'color3', node)
    gamma = doc.input(node, 'colGamma', 'color3')
    if not _is(gamma, 1.0):
        exponent = doc.op('divide', 'color3', (1.0, 1.0, 1.0), gamma, node + '_exponent') \
            if isinstance(gamma, Ref) else tuple(1.0 / g if g else 0.0 for g in gamma)
        color = doc.op('power', 'color3', color, exponent, node + '_gamma')
    if cmds.getAttr(node + '.colClamp'):
        color = doc.node('clamp', 'color3', [
            ('in', 'color3', color), ('low', 'color3', doc.input(node, 'colClampMin', 'color3')),
            ('high', 'color3', doc.input(node, 'colClampMax', 'color3'))], node + '_clamp')
    return _const(doc, color, 'color3', node)


def _rgb_to_hsv(doc, node, attr):
    if attr != 'outHsv' or not _has_inputs(node):
        return None
    hsv = doc.unary('rgbtohsv', 'color3', doc.input(node, 'inRgb', 'color3'), node)
    return doc.op('multiply', 'color3', hsv, (360.0, 1.0, 1.0), node + '_degrees')


def _hsv_to_rgb(doc, node, attr):
    if attr != 'outRgb' or not _has_inputs(node):
        return None
    hsv = doc.op('multiply', 'color3', doc.input(node, 'inHsv', 'color3'),
                 (1.0 / 360.0, 1.0, 1.0), node + '_turns')
    return doc.unary('hsvtorgb', 'color3', hsv, node)


# Maya ramp attribute interpolations: None, Linear, Smooth, Spline.
# shortcut: Spline as Linear (Maya's is a Catmull-Rom spline through the keys).
CURVE_INTERPOLATIONS = ('none', 'linear', 'smooth', 'linear')


def _curve_entries(doc, node, attr, value_attr, type):
    """Keys of a Maya ramp attribute (remapValue.value, remapColor.red, ...)."""
    keys = []
    for i in cmds.getAttr('%s.%s' % (node, attr), multiIndices=True) or []:
        key = '%s[%d].%s_' % (attr, i, attr)
        keys.append((cmds.getAttr('%s.%sPosition' % (node, key)),
                     doc.input(node, key + value_attr, type),
                     CURVE_INTERPOLATIONS[cmds.getAttr('%s.%sInterp' % (node, key)) or 0]))
    return keys


def _remap(doc, value, low, high, out_low, out_high, type, base):
    return doc.node('remap', type, [('in', type, value), ('inlow', 'float', low),
                                    ('inhigh', 'float', high), ('outlow', 'float', out_low),
                                    ('outhigh', 'float', out_high)], base)


def _ranges(doc, node):
    return [doc.input(node, a, 'float') for a in ('inputMin', 'inputMax', 'outputMin',
                                                   'outputMax')]


def _remap_value(doc, node, attr):
    if attr not in ('outValue', 'outColor') or not _has_inputs(node):
        return None
    in_min, in_max, out_min, out_max = _ranges(doc, node)
    t = _remap(doc, doc.input(node, 'inputValue', 'float'), in_min, in_max, 0.0, 1.0, 'float',
               node + '_t')
    if attr == 'outValue':
        type, curve = 'float', doc.ramp(t, _curve_entries(doc, node, 'value', 'FloatValue',
                                                          'float'), 'float', node + '_value')
    else:
        type, curve = 'color3', doc.ramp(t, _curve_entries(doc, node, 'color', 'Color',
                                                           'color3'), 'color3', node + '_color')
    if curve is None:
        return None
    return _remap(doc, curve, 0.0, 1.0, out_min, out_max, type, node)


def _remap_channels(doc, node, color, ramps, base):
    in_min, in_max, out_min, out_max = _ranges(doc, node)
    channels = []
    for i, ramp in enumerate(ramps):
        c = doc.extract(color, i) if isinstance(color, Ref) else color[i]
        t = _remap(doc, c, in_min, in_max, 0.0, 1.0, 'float', '%s_%s_t' % (base, ramp))
        curve = doc.ramp(t, _curve_entries(doc, node, ramp, 'FloatValue', 'float'), 'float',
                         '%s_%s' % (base, ramp))
        channels.append(c if curve is None else
                        _remap(doc, curve, 0.0, 1.0, out_min, out_max, 'float',
                               '%s_%s_out' % (base, ramp)))
    return doc.node('combine3', 'color3', [('in%d' % (i + 1), 'float', c)
                                           for i, c in enumerate(channels)], base)


def _remap_color(doc, node, attr):
    if attr != 'outColor' or not _has_inputs(node):
        return None
    return _remap_channels(doc, node, doc.input(node, 'color', 'color3'),
                           ('red', 'green', 'blue'), node)


def _remap_hsv(doc, node, attr):
    if attr != 'outColor' or not _has_inputs(node):
        return None
    hsv = doc.unary('rgbtohsv', 'color3', doc.input(node, 'color', 'color3'), node + '_hsv')
    hsv = _remap_channels(doc, node, hsv, ('hue', 'saturation', 'value'), node + '_remap')
    return doc.unary('hsvtorgb', 'color3', hsv, node)


def _facing(doc, node):
    """Cosine of the angle between the normal and the view direction (Maya's facing ratio)."""
    weight = doc.node('cycles_layer_weight', 'multioutput', [('blend', 'float', 0.5)],
                      node + '_weight')
    return doc.one_minus(Ref(weight.name, 'float', 'facing'), 'float')


def _sampler_info(doc, node, attr):
    if attr == 'facingRatio':
        return _facing(doc, node)
    if attr == 'uvCoord':
        return doc.node('texcoord', 'vector2', [('index', 'integer', 0)], node + '_uv')
    if attr == 'flippedNormal':
        geometry = doc.node('cycles_geometry', 'multioutput', [], node + '_geometry')
        return Ref(geometry.name, 'float', 'backfacing')
    if attr in ('pointWorld', 'pointObj'):
        return doc.node('position', 'vector3', [
            ('space', 'string', 'world' if attr == 'pointWorld' else 'object')], node + '_' + attr)
    return None


def _vector_product(doc, node, attr):
    if attr != 'output' or not _has_inputs(node):
        return None
    operation = cmds.getAttr(node + '.operation')
    if operation not in (1, 2):
        return None  # shortcut: matrix products are not translated.
    in1 = doc.input(node, 'input1', 'vector3')
    in2 = doc.input(node, 'input2', 'vector3')
    normalize = cmds.getAttr(node + '.normalizeOutput')
    if operation == 1:
        if normalize:
            in1 = doc.unary('normalize', 'vector3', in1, node + '_n1')
            in2 = doc.unary('normalize', 'vector3', in2, node + '_n2')
        return doc.cast(doc.node('dotproduct', 'float', [('in1', 'vector3', in1),
                                                         ('in2', 'vector3', in2)], node),
                        'vector3')
    ref = doc.node('crossproduct', 'vector3', [('in1', 'vector3', in1), ('in2', 'vector3', in2)],
                   node)
    return doc.unary('normalize', 'vector3', ref, node + '_normalize') if normalize else ref


def _math(categories, inputs, output, type):
    """Binary math nodes: Arnold's aiAdd, ..., lookdevKit's floatMath and colorMath (categories
    by operation)."""
    def translate(doc, node, attr):
        if attr != output or not _has_inputs(node):
            return None
        category = categories
        if not isinstance(category, str):
            operation = cmds.getAttr(node + '.operation')
            category = categories[operation] if operation < len(categories) else None
            if category is None:
                return None
        return doc.op(category, type, doc.input(node, inputs[0], type),
                      doc.input(node, inputs[1], type), node)
    return translate


# floatMath operations; colorMath's Min and Max pick a color by luminance (not translated).
FLOAT_MATH = ('add', 'subtract', 'multiply', 'divide', 'min', 'max', 'power')
COLOR_MATH = ('add', 'subtract', 'multiply', 'divide')


def _ai_range(doc, node, attr):
    if attr != 'outColor' or not _has_inputs(node):
        return None
    # shortcut: smoothstep, contrast, bias and gain are not translated.
    return doc.node('remap', 'color3', [
        ('in', 'color3', doc.input(node, 'input', 'color3')),
        ('inlow', 'float', doc.input(node, 'inputMin', 'float')),
        ('inhigh', 'float', doc.input(node, 'inputMax', 'float')),
        ('outlow', 'float', doc.input(node, 'outputMin', 'float')),
        ('outhigh', 'float', doc.input(node, 'outputMax', 'float'))], node)


def _ai_facing_ratio(doc, node, attr):
    if attr != 'outValue':
        return None
    # shortcut: bias and gain are not translated.
    facing = _facing(doc, node)
    if cmds.getAttr(node + '.linear'):
        angle = doc.unary('acos', 'float', facing, node + '_angle')
        facing = doc.one_minus(doc.op('multiply', 'float', angle, 2.0 / math.pi,
                                      node + '_linear'), 'float')
    return doc.one_minus(facing, 'float') if cmds.getAttr(node + '.invert') else facing


TEXTURES = {
    'file': _file,
    'aiImage': _ai_image,
    'place2dTexture': _place2d,
    'bump2d': _bump2d,
    'aiBump2d': _ai_bump2d,
    'aiNormalMap': _ai_normal_map,
    'checker': _checker,
    'ramp': _ramp,
    'layeredTexture': _layered_texture,
    'blendColors': _blend_colors,
    'reverse': _reverse,
    'multiplyDivide': _multiply_divide,
    'plusMinusAverage': _plus_minus_average,
    'clamp': _clamp,
    'condition': _condition,
    'setRange': _set_range,
    'gammaCorrect': _gamma_correct,
    'contrast': _contrast,
    'luminance': _luminance,
    'rgbToHsv': _rgb_to_hsv,
    'hsvToRgb': _hsv_to_rgb,
    'remapValue': _remap_value,
    'remapColor': _remap_color,
    'remapHsv': _remap_hsv,
    'samplerInfo': _sampler_info,
    'vectorProduct': _vector_product,
    'aiAdd': _math('add', ('input1', 'input2'), 'outColor', 'color3'),
    'aiSubtract': _math('subtract', ('input1', 'input2'), 'outColor', 'color3'),
    'aiMultiply': _math('multiply', ('input1', 'input2'), 'outColor', 'color3'),
    'aiDivide': _math('divide', ('input1', 'input2'), 'outColor', 'color3'),
    'aiRange': _ai_range,
    'aiFacingRatio': _ai_facing_ratio,
    'colorCorrect': _color_correct,
    'floatMath': _math(FLOAT_MATH, ('floatA', 'floatB'), 'outFloat', 'float'),
    'colorMath': _math(COLOR_MATH, ('colorA', 'colorB'), 'outColor', 'color3'),
}


def document(shader):
    """MaterialX document of a Maya surface shader, '' if it has no translation."""
    if cmds.nodeType(shader) not in SURFACES and not is_cycles_shader(shader):
        return ''
    doc = Document(shader)
    text = doc.xml()
    for node_type in sorted(doc.unsupported - _warned):
        _warned.add(node_type)
        om.MGlobal.displayWarning('Cycles: %s nodes are not translated, their attribute values '
                                  'are used instead' % node_type)
    return text


_warned = set()


# Keeping the documents of the scene's shaders up to date

def _plug(node, attr):
    selection = om.MSelectionList()
    selection.add('%s.%s' % (node, attr))
    return selection.getPlug(0)


def _mobject(name):
    selection = om.MSelectionList()
    selection.add(name)
    return selection.getDependNode(0)


def write(shader, text, force=False):
    """Set the document attribute of a shader, through the API: no undo queue entries. force: also
    the same text, for files that changed."""
    fn = om.MFnDependencyNode(_mobject(shader))
    if not fn.hasAttribute(DOC_ATTR):
        if not text:
            return
        typed = om.MFnTypedAttribute()
        attr = typed.create(DOC_ATTR, DOC_ATTR, om.MFnData.kString)
        typed.storable = False
        typed.hidden = True
        fn.addAttribute(attr)
    plug = fn.findPlug(DOC_ATTR, False)
    if force or plug.asString() != text:
        plug.setString(text)


def update(shader, force=False):
    """Write the document of a shader. One that fails does not stop the others, or a render."""
    try:
        write(shader, document(shader), force)
    except Exception as e:
        om.MGlobal.displayWarning('Cycles: no MaterialX document for the shader %s: %s: %s' % (
            shader, type(e).__name__, e))


def shading_group_source(shader, attr):
    """(node, attribute) connected to an attribute of the first shading group of a shader."""
    engines = cmds.listConnections(shader, type='shadingEngine', source=False,
                                   destination=True) or []
    src = cmds.listConnections('%s.%s' % (engines[0], attr), source=True, destination=False,
                               plugs=True, skipConversionNodes=True) if engines else None
    return src[0].split('.', 1) if src else None


DISPLACEMENT_METHODS = {'bump': 'bump', 'true': 'true', 'displacement': 'true', 'both': 'both'}


def _displacement_method(node):
    """Cycles displacement method of a displacement node: its optional cyclesDisplacementMethod
    attribute (enum or string: bump, true/displacement, both), None for the delegate's default
    (both: displaced surface plus bump for finer detail)."""
    if not cmds.attributeQuery('cyclesDisplacementMethod', node=node, exists=True):
        return None
    plug = node + '.cyclesDisplacementMethod'
    enum = cmds.attributeQuery('cyclesDisplacementMethod', node=node, enum=True)
    value = str(cmds.getAttr(plug, asString=True) if enum else cmds.getAttr(plug) or '')
    return DISPLACEMENT_METHODS.get((value.strip().lower().split() or [''])[0])


def terminal_nodes(shader):
    """Displacement node of the shading group of a shader and the volume shader of Cycles
    surface shaders, which its document includes (Document.displacement, cycles_terminals)."""
    attrs = ['displacementShader']
    if nodes.describe(shader):
        attrs.append('volumeShader')
    return [src[0] for src in (shading_group_source(shader, a) for a in attrs) if src]


def surface_shaders():
    shaders = set()
    for engine in cmds.ls(type='shadingEngine') or []:
        for shader in cmds.listConnections(engine + '.surfaceShader', source=True,
                                           destination=False) or []:
            if cmds.nodeType(shader) in SURFACES or is_cycles_shader(shader):
                shaders.add(shader)
    return shaders


class _Sync(Watcher):
    def add_callbacks(self):
        return [om.MDGMessage.addConnectionCallback(self.on_connection)]

    def trigger(self, node, shader):
        # Dirty propagation brings the changes of the whole upstream network here.
        return om.MNodeMessage.addNodeDirtyPlugCallback(node.object(), self.on_dirty, shader)

    def on_connection(self, src, dst, made, *_):
        # Shaders assigned or replaced; connections into tracked shaders dirty them.
        if dst.node().apiType() == om.MFn.kShadingEngine:
            self.on_scene()

    def on_dirty(self, node, plug, shader):
        if plug.partialName(useLongNames=True) == DOC_ATTR or not shader.isValid():
            return
        self.mark(shader)
        self.schedule()

    def run(self):
        if not self.callbacks:
            return
        if self.rescan:
            self.rescan = False
            # The shaders, and the volume and displacement shaders of their shading groups (in
            # the documents of Cycles shaders): (node, shader).
            items = []
            for shader in surface_shaders():
                shader_obj = _mobject(shader)
                items += [(_mobject(node), shader_obj)
                          for node in [shader] + terminal_nodes(shader)]
            for _, shader in self.watch_only(items):
                self.mark(shader)
        for obj in self.take_dirty():
            update(om.MFnDependencyNode(obj).name())


_sync = _Sync()


def enabled():
    return not cmds.optionVar(exists=SYNC_VAR) or bool(cmds.optionVar(query=SYNC_VAR))


def set_enabled(value):
    cmds.optionVar(intValue=(SYNC_VAR, int(bool(value))))
    if value:
        _sync.start()
    else:
        _sync.stop()
        remove_all()


def sync_all():
    """Write the documents of every surface shader again."""
    for shader in surface_shaders():
        update(shader)


def sync_frame():
    """Write the documents of the shaders that the new time changed. Not only the ones marked by
    their callback: it does not come in batch mode before the event loop runs."""
    marked = {om.MFnDependencyNode(obj).name() for obj in _sync.take_dirty()}
    for shader in surface_shaders():
        if shader in marked or cmds.ls(cmds.listHistory([shader] + terminal_nodes(shader)),
                                       type=ANIMATION):
            update(shader)


def refresh(node):
    """Write the documents of the shaders using a Script node again, also unchanged: its shader
    file may have changed."""
    if not enabled():
        return
    for shader in surface_shaders():
        if node in (cmds.listHistory([shader] + terminal_nodes(shader)) or []):
            update(shader, force=True)
    _sync.on_scene()  # It may be a surface shader only now.


def remove_all():
    """Remove the document attributes: mayaHydra's own translation is used again."""
    for node in cmds.ls(materials=True) or []:
        fn = om.MFnDependencyNode(_mobject(node))
        if fn.hasAttribute(DOC_ATTR):
            fn.removeAttribute(fn.attribute(DOC_ATTR))


def startup():
    if enabled():
        _sync.start()


def shutdown():
    _sync.stop()

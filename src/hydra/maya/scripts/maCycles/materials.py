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

from . import defer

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
            'aiMixShader'} | set(LEGACY)


def colorspace(name):
    """MaterialX color space of a Maya input color space, '' to let Cycles decide."""
    name = (name or '').lower()
    if 'raw' in name:
        return 'raw'
    if 'acescg' in name:
        return 'acescg'
    if 'linear' in name and ('709' in name or 'srgb' in name):
        return 'lin_rec709'
    if 'srgb' in name:
        return 'srgb_texture'
    return ''


class Ref(object):
    """Output of a MaterialX node of the document."""
    __slots__ = ('name', 'type')

    def __init__(self, name, type):
        self.name = name
        self.type = type


def _fmt(type, value):
    if type == 'boolean':
        return 'true' if value else 'false'
    if type == 'integer':
        return str(int(value))
    if type in ('float',):
        return '%.6g' % value
    if type in ('color3', 'vector3', 'vector2', 'color4', 'vector4'):
        return ', '.join('%.6g' % v for v in value)
    return str(value)


class Document(object):
    """MaterialX document of a Maya surface shader: the shader nodes, and the texture nodes in
    one node graph."""

    def __init__(self, shader):
        self.shader = shader
        self.graph = []
        self.shaders = []
        self.names = set()
        self.cache = {}
        self.visiting = set()
        self.unsupported = set()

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
        return ref

    def xml(self):
        surface = self.surface(self.shader)
        if surface is None:
            return ''
        material = self.unique('M_' + self.shader)
        graph_name = self.unique('NG_' + self.shader)
        shader_names = {ref.name for _, ref, _ in self.shaders}
        outputs = {}

        def element(category, ref, inputs, in_graph):
            lines = ['<%s name=%s type=%s>' % (category, quoteattr(ref.name), quoteattr(ref.type))]
            for item in inputs:
                name, type, value = item[:3]
                attrs = 'name=%s type=%s' % (quoteattr(name), quoteattr(type))
                if isinstance(value, Ref):
                    if in_graph or value.name in shader_names:
                        attrs += ' nodename=%s' % quoteattr(value.name)
                    else:
                        output = outputs.setdefault(value.name, ('out_' + value.name, value.type))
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
            for node, (output, type) in sorted(outputs.items()):
                graph.append('  <output name=%s type=%s nodename=%s />'
                             % (quoteattr(output), quoteattr(type), quoteattr(node)))
            graph.append('</nodegraph>')
        else:
            graph = []
        lines = ['<?xml version="1.0"?>', '<materialx version="1.38">'] + graph + body + [
            '<surfacematerial name=%s type="material">' % quoteattr(material),
            '  <input name="surfaceshader" type="surfaceshader" nodename=%s />'
            % quoteattr(surface.name),
            '</surfacematerial>',
            '</materialx>',
        ]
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
            return tuple(float(v) for v in value[:size])
        if isinstance(value, tuple):
            value = value[0]
        if type == 'boolean':
            return bool(value)
        if type == 'integer':
            return int(value)
        return float(value)

    def input(self, node, attr, type):
        """Value of a Maya attribute for a MaterialX input: the translated network connected to
        it, else its value."""
        ref = self.connected(node, attr, type)
        if ref is not None:
            return ref
        if type in ('color3', 'vector3'):
            # Components connected one by one, like a color from three file outAlpha
            children = cmds.attributeQuery(attr, node=node, listChildren=True) or []
            if len(children) == 3 and any(self.source(node, c) for c in children):
                parts = [self.input(node, c, 'float') for c in children]
                return self.node('combine3', type,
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
        elif not translate:
            self.unsupported.add(node_type)
        return None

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
        return self.node('extract', 'float', [('in', ref.type, ref), ('index', 'integer', index)],
                         '%s_%d' % (ref.name, index))

    def luminance(self, ref):
        """Rec. 709 luminance of a color3. MaterialX's luminance node is a node graph with a
        switch, which Cycles does not translate."""
        return self.node('dotproduct', 'float', [('in1', 'vector3', self.cast(ref, 'vector3')),
                                                 ('in2', 'vector3', (0.2126, 0.7152, 0.0722))],
                         ref.name + '_luminance')

    def one_minus(self, value, type):
        if isinstance(value, Ref):
            return self.node('invert', type, [('in', type, value)], value.name + '_inv')
        return tuple(1.0 - v for v in value)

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
            ref = self.mix(node)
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
                roughness = power if isinstance(power, Ref) else math.sqrt(2.0 / (power + 2.0))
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

    def mix(self, node):
        """aiMixShader: shader1 to shader2 by mix (its add mode blends too)."""
        shaders = []
        for attr in ('shader1', 'shader2'):
            src = self.source(node, attr)
            shaders.append(self.surface(src[0]) if src else None)
        if shaders[0] is None or shaders[1] is None:
            return shaders[0] or shaders[1]
        return self.node('mix', 'surfaceshader', [
            ('fg', 'surfaceshader', shaders[1]),
            ('bg', 'surfaceshader', shaders[0]),
            ('mix', 'float', self.input(node, 'mix', 'float')),
        ], 'SR_' + node, shader=True)


# Texture nodes: (document, node, output attribute) -> Ref or None

def _image(doc, node, attr, path, space, uv, gain=None, offset=None):
    if attr not in ('outColor', 'outAlpha'):
        return None
    if path and not os.path.isabs(path):
        path = cmds.workspace(expandName=path)
    inputs = [('file', 'filename', path or '', space)]
    if uv is not None:
        inputs.append(('texcoord', 'vector2', uv))
    if attr == 'outAlpha':
        return doc.extract(doc.node('image', 'color4', inputs, node + '_rgba'), 3)
    ref = doc.node('image', 'color3', inputs, node)
    if gain is not None and gain != (1.0, 1.0, 1.0):
        ref = doc.node('multiply', 'color3', [('in1', 'color3', ref), ('in2', 'color3', gain)],
                       node + '_gain')
    if offset is not None and offset != (0.0, 0.0, 0.0):
        ref = doc.node('add', 'color3', [('in1', 'color3', ref), ('in2', 'color3', offset)],
                       node + '_offset')
    return ref


def _file(doc, node, attr):
    tiled = cmds.getAttr(node + '.uvTilingMode')
    path = cmds.getAttr(node + ('.computedFileTextureNamePattern' if tiled else
                                '.fileTextureName'))
    if attr == 'outAlpha' and cmds.getAttr(node + '.alphaIsLuminance'):
        color = doc.output(node, 'outColor')
        return doc.luminance(color) if color is not None else None
    ref = _image(doc, node, attr, path, colorspace(cmds.getAttr(node + '.colorSpace')),
                 doc.uv(node, 'uvCoord'), doc.input(node, 'colorGain', 'color3'),
                 doc.input(node, 'colorOffset', 'color3'))
    if ref is not None and attr == 'outColor' and cmds.getAttr(node + '.invert'):
        ref = doc.one_minus(ref, 'color3')
    return ref


def _ai_image(doc, node, attr):
    space = cmds.getAttr(node + '.colorSpace') if cmds.attributeQuery(
        'colorSpace', node=node, exists=True) else ''
    return _image(doc, node, attr, cmds.getAttr(node + '.filename'), colorspace(space),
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
        uv = doc.node('rotate2d', 'vector2', [('in', 'vector2', uv), ('amount', 'float', rotate)],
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
    if attr != 'outColor':
        return None
    inputs = [
        ('color1', 'color3', doc.input(node, 'color1', 'color3')),
        ('color2', 'color3', doc.input(node, 'color2', 'color3')),
        ('uvtiling', 'vector2', (4.0, 4.0)),
    ]
    uv = doc.uv(node, 'uvCoord')
    if uv is not None:
        inputs.append(('texcoord', 'vector2', uv))
    return doc.node('checkerboard', 'color3', inputs, node)


def _blend_colors(doc, node, attr):
    if attr != 'output':
        return None
    # output = color1 * blender + color2 * (1 - blender)
    return doc.node('mix', 'color3', [
        ('fg', 'color3', doc.input(node, 'color1', 'color3')),
        ('bg', 'color3', doc.input(node, 'color2', 'color3')),
        ('mix', 'float', doc.input(node, 'blender', 'float')),
    ], node)


def _reverse(doc, node, attr):
    if attr != 'output':
        return None
    return doc.one_minus(doc.input(node, 'input', 'color3'), 'color3') if doc.source(
        node, 'input') else None


def _multiply_divide(doc, node, attr):
    if attr != 'output':
        return None
    operation = cmds.getAttr(node + '.operation')
    in1 = doc.input(node, 'input1', 'color3')
    if operation == 0:
        return in1 if isinstance(in1, Ref) else None
    category = {1: 'multiply', 2: 'divide', 3: 'power'}[operation]
    return doc.node(category, 'color3', [('in1', 'color3', in1),
                                         ('in2', 'color3', doc.input(node, 'input2', 'color3'))],
                    node)


def _luminance(doc, node, attr):
    if attr != 'outValue':
        return None
    value = doc.connected(node, 'value', 'color3')
    return doc.luminance(value) if value is not None else None


TEXTURES = {
    'file': _file,
    'aiImage': _ai_image,
    'place2dTexture': _place2d,
    'bump2d': _bump2d,
    'aiNormalMap': _ai_normal_map,
    'checker': _checker,
    'blendColors': _blend_colors,
    'reverse': _reverse,
    'multiplyDivide': _multiply_divide,
    'luminance': _luminance,
}


def document(shader):
    """MaterialX document of a Maya surface shader, '' if it has no translation."""
    if cmds.nodeType(shader) not in SURFACES:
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

def _mobject(name):
    selection = om.MSelectionList()
    selection.add(name)
    return selection.getDependNode(0)


def write(shader, text):
    """Set the document attribute of a shader, through the API: no undo queue entries."""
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
    if plug.asString() != text:
        plug.setString(text)


def surface_shaders():
    shaders = set()
    for engine in cmds.ls(type='shadingEngine') or []:
        for shader in cmds.listConnections(engine + '.surfaceShader', source=True,
                                           destination=False) or []:
            if cmds.nodeType(shader) in SURFACES:
                shaders.add(shader)
    return shaders


class _Sync(object):
    def __init__(self):
        self.callbacks = []
        self.shader_callbacks = {}
        self.dirty = set()
        self.rescan = False

    def start(self):
        if self.callbacks:
            return
        for message in (om.MSceneMessage.kAfterOpen, om.MSceneMessage.kAfterNew,
                        om.MSceneMessage.kAfterImport, om.MSceneMessage.kAfterCreateReference,
                        om.MSceneMessage.kAfterLoadReference):
            self.callbacks.append(om.MSceneMessage.addCallback(message, self.on_scene))
        self.callbacks.append(om.MDGMessage.addConnectionCallback(self.on_connection))
        self.on_scene()

    def stop(self):
        for callback in self.callbacks + [c for _, c in self.shader_callbacks.values()]:
            try:
                om.MMessage.removeCallback(callback)
            except RuntimeError:
                pass
        self.callbacks = []
        self.shader_callbacks = {}
        self.dirty.clear()

    def schedule(self):
        # Every change queues a flush, which does nothing when nothing is dirty.
        defer(self.flush)

    def on_scene(self, *_):
        self.rescan = True
        self.schedule()

    def on_connection(self, src, dst, made, *_):
        # Shaders assigned or replaced; connections into tracked shaders dirty them.
        if dst.node().apiType() == om.MFn.kShadingEngine:
            self.rescan = True
            self.schedule()

    def on_dirty(self, node, plug, *_):
        if plug.partialName(useLongNames=True) == DOC_ATTR:
            return
        self.dirty.add(om.MFnDependencyNode(node).name())
        self.schedule()

    def flush(self):
        if not self.callbacks:
            return
        if self.rescan:
            self.rescan = False
            shaders = surface_shaders()
            handles = {}
            for shader in shaders:
                obj = _mobject(shader)
                handles[om.MObjectHandle(obj).hashCode()] = (obj, shader)
            for key in list(self.shader_callbacks):
                handle, callback = self.shader_callbacks[key]
                if key not in handles or not handle.isValid():
                    try:
                        om.MMessage.removeCallback(callback)
                    except RuntimeError:
                        pass
                    del self.shader_callbacks[key]
            for key, (obj, shader) in handles.items():
                if key not in self.shader_callbacks:
                    # Dirty propagation brings the changes of the whole upstream network here.
                    callback = om.MNodeMessage.addNodeDirtyPlugCallback(obj, self.on_dirty)
                    self.shader_callbacks[key] = (om.MObjectHandle(obj), callback)
                    self.dirty.add(shader)
        dirty, self.dirty = self.dirty, set()
        for shader in dirty:
            if not cmds.objExists(shader):
                continue
            try:
                write(shader, document(shader))
            except Exception as e:  # Keep the other shaders going.
                om.MGlobal.displayWarning('Cycles: no MaterialX document for %s: %s' % (shader, e))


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
        write(shader, document(shader))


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

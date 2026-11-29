# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Viewport 2.0 shading of the Cycles shader nodes.

mayaHydra gives meshes the UVs (and other streams) that their VP2 shading asks for. Without a
VP2 shading Cycles nodes drew with Maya's default material, which asks for none: Cycles networks
that use UVs (image textures, Texture Coordinate) rendered with UV 0 in Cycles viewports.
Surface nodes shade like a lambert of their first color input; texture nodes with a color output
read the UVs (grey in VP2), so their meshes get UV streams.
"""

import maya.api.OpenMayaRender as omr

SURFACE = 'drawdb/shader/surface/maCyclesSurface'
TEXTURE = 'drawdb/shader/texture/2d/maCyclesTexture'
REGISTRANT = 'maCyclesVP2'
FRAGMENT = 'maCyclesUvTexture'

_FRAGMENT_XML = '''<fragment uiName="%(name)s" name="%(name)s" type="plumbing" class="ShadeFragment" version="1.0" feature_level="0">
  <description><![CDATA[Cycles texture node in VP2: grey, reads the UVs.]]></description>
  <properties>
    <float2 name="uvCoord" semantic="mayaUvCoordSemantic" flags="varyingInputParam" />
  </properties>
  <values></values>
  <outputs>
    <float3 name="outColor" />
  </outputs>
  <implementation>
    <implementation render="OGSRenderer" language="GLSL" lang_version="3.0">
      <function_name val="%(name)s" />
      <source><![CDATA[
vec3 %(name)s(vec2 uv) { return vec3(0.5) + 0.0 * vec3(uv, 0.0); }
]]></source>
    </implementation>
    <implementation render="OGSRenderer" language="HLSL" lang_version="11.0">
      <function_name val="%(name)s" />
      <source><![CDATA[
float3 %(name)s(float2 uv) { return float3(0.5, 0.5, 0.5) + 0.0 * float3(uv, 0.0); }
]]></source>
    </implementation>
    <implementation render="OGSRenderer" language="Cg" lang_version="2.1">
      <function_name val="%(name)s" />
      <source><![CDATA[
float3 %(name)s(float2 uv) { return float3(0.5, 0.5, 0.5) + 0.0 * float3(uv, 0.0); }
]]></source>
    </implementation>
  </implementation>
</fragment>''' % {'name': FRAGMENT}


def surface_classification(data):
    return ':' + SURFACE if data['kind'] == 'surface' else ''


def texture_classification(data):
    outputs = [o['attr'] for o in data['outputs']]
    return ':' + TEXTURE if data['kind'] == 'utility' and 'outColor' in outputs else ''


class _Surface(omr.MPxSurfaceShadingNodeOverride):
    def __init__(self, obj):
        super(_Surface, self).__init__(obj)
        from . import nodes
        import maya.api.OpenMaya as om
        data = nodes.find(om.MFnDependencyNode(obj).typeName) or {'params': []}
        colors = [p['attr'] for p in data['params'] if p['type'] == 'color']
        self._color = colors[0] if colors else None

    @staticmethod
    def creator(obj):
        return _Surface(obj)

    def supportedDrawAPIs(self):
        return omr.MRenderer.kAllDevices

    def fragmentName(self):
        return 'mayaLambertSurface'

    def getCustomMappings(self, mappings):
        # Attributes named like a fragment parameter (color) map by themselves.
        if self._color and self._color != 'color':
            mappings.append(omr.MAttributeParameterMapping('color', self._color, True, True))


class _Texture(omr.MPxShadingNodeOverride):
    @staticmethod
    def creator(obj):
        return _Texture(obj)

    def supportedDrawAPIs(self):
        return omr.MRenderer.kAllDevices

    def fragmentName(self):
        return FRAGMENT


def register():
    """Fragment and overrides; False in batch (no renderer)."""
    fragments = omr.MRenderer.getFragmentManager()
    if fragments is None:
        return False
    if not fragments.hasFragment(FRAGMENT):
        fragments.addShadeFragmentFromBuffer(_FRAGMENT_XML.encode(), False)
    omr.MDrawRegistry.registerSurfaceShadingNodeOverrideCreator(SURFACE, REGISTRANT,
                                                                _Surface.creator)
    omr.MDrawRegistry.registerShadingNodeOverrideCreator(TEXTURE, REGISTRANT, _Texture.creator)
    return True


def deregister():
    try:
        omr.MDrawRegistry.deregisterSurfaceShadingNodeOverrideCreator(SURFACE, REGISTRANT)
        omr.MDrawRegistry.deregisterShadingNodeOverrideCreator(TEXTURE, REGISTRANT)
    except RuntimeError:
        pass

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Generate the Maya Cycles shader nodes from the Cycles shader node registry.

Reads shader_nodes.json (written by shaders_node_dump) and Blender's node layouts, like the
Houdini HDAs of hcycles (houdini/src/shader2hda.py), and writes:

- cycles_nodes.json: one Maya node type per Cycles shader node, with its attributes in Blender's
  order, labels, menus, ranges, panels and defaults (read by the maCycles plug-in, nodes.py).
- cycles_nodes.mtlx: a MaterialX node definition per Cycles node ("cycles_<node>"), found by
  UsdMtlx through PXR_MTLX_PLUGIN_SEARCH_PATHS. The plug-in writes Maya networks of these nodes as
  MaterialX documents, UsdMtlx gives them the node definition name as shader id, and the render
  delegate creates the Cycles node of that name.

UsdMtlx only makes a shader of the node connected to the material: closures linked into other
closures must be node graph nodes, of a data type like BSDF. Closure nodes therefore get one node
definition per use, with a suffix the render delegate ignores: cycles_<node> (surfaceshader, the
material's surface), cycles_<node>__volume (volumeshader) and cycles_<node>__BSDF (linked into
another closure).

mayaHydra only reads the surface of a material. Surfaces with a displacement therefore use
cycles_displaced__<definition>, the surface's definition plus an input for the displacement, which
the render delegate makes the displacement terminal again.

Usage: mayapy shader2maya.py <shader_nodes.json> <blender_node_layouts.json> <out dir>
"""

import hashlib
import json
import math
import os
import re
import sys
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "nodes"))
import blender_layout  # noqa: E402

# Maya node ids of the nodes: a hash of the Cycles node name in a block of the range Autodesk
# keeps for plug-ins that are not distributed (0 to 0x7ffff).
# shortcut: ids from the development range, register a block with Autodesk (ADN) before the
# plug-in is distributed widely; binary scenes (.mb) store the ids, ASCII scenes the type names.
ID_BASE = 0x40000
ID_RANGE = 0x40000

# Attributes every Maya node has.
RESERVED_ATTRS = {"message", "caching", "frozen", "isHistoricallyInteresting", "nodeState",
                  "binMembership", "renderDocument"}

# Cycles socket type -> (Maya attribute type, MaterialX type)
TYPES = {
    "float": ("float", "float"),
    "int": ("int", "integer"),
    "uint": ("int", "integer"),
    "boolean": ("boolean", "boolean"),
    "color": ("color", "color3"),
    "vector": ("vector", "vector3"),
    "point": ("vector", "vector3"),
    "normal": ("vector", "vector3"),
    "point2": ("point2", "vector2"),
    "string": ("string", "string"),
    "menu": ("menu", "string"),
    "closure": ("closure", "BSDF"),
}

# Sockets Maya shows as file names with a browser.
FILENAME_SOCKETS = {"filename"}


def camel(name):
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", name) if p]
    if not parts:
        return name
    return parts[0][:1].lower() + parts[0][1:] + "".join(p[:1].upper() + p[1:] for p in parts[1:])


def pascal(name):
    c = camel(name)
    return c[:1].upper() + c[1:]


def node_kind(node):
    """surface, volume, displacement (shader classification) or utility."""
    if node["name"] in ("displacement", "vector_displacement"):
        return "displacement"
    if any(o["type"] == "closure" for o in node["outputs"]):
        return "volume" if "volume" in node["name"] else "surface"
    return "utility"


def maya_default(param, maya_type):
    value = param["default"]
    if maya_type == "menu":
        return value
    if value is None:
        return None
    if param.get("degrees") and maya_type in ("float", "vector"):
        if isinstance(value, list):
            return [math.degrees(v) for v in value]
        return math.degrees(value)
    return value


def maya_range(param):
    r = param.get("range")
    if not r:
        return None
    low, high, low_strict, high_strict = r
    if param.get("degrees"):
        low, high = math.degrees(low), math.degrees(high)
    return [low, high, low_strict, high_strict]


def maya_node(cycles_node, layouts, problems, used_ids):
    name = cycles_node["name"]
    label, panels, params = blender_layout.node_layout(cycles_node, layouts, problems)
    kind = node_kind(cycles_node)
    attrs = set(RESERVED_ATTRS)

    def unique(attr):
        base, i = attr, 1
        while attr in attrs:
            attr = "%s%d" % (base, i)
            i += 1
        attrs.add(attr)
        return attr

    out_params = []
    mtlx_inputs = {}
    for param in params:
        socket = param["socket"]
        if param.get("ramp"):
            maya_type = "ramp"
            # MaterialX 1.38 has no color3 or vector3 arrays: tables are flat float arrays.
            mtlx_type = "floatarray"
        elif socket["type"] in TYPES:
            maya_type, mtlx_type = TYPES[socket["type"]]
        else:
            continue  # matrix and node sockets
        # MaterialX and USD names have no dots (tex_mapping.scale), the delegate ignores them.
        mtlx_inputs.setdefault(socket["name"].replace(".", "_"), mtlx_type)
        if param["hidden"]:
            continue
        linkable = param.get("linkable", True) and socket.get("linkable", True) and \
            maya_type not in ("menu", "string", "ramp")
        entry = {
            "attr": unique(camel(param.get("name") or socket["name"])),
            "socket": socket["name"],
            "label": param["label"],
            "type": maya_type,
            "mtlx": mtlx_type,
        }
        default = maya_default(param, maya_type)
        if default is not None and maya_type not in ("closure", "ramp"):
            entry["default"] = default
        if param["menu"]:
            entry["menu"] = [[token, label] for token, label in param["menu"]]
        r = maya_range(param)
        if r and maya_type in ("float", "int"):
            entry["range"] = r
        if param["panel"]:
            entry["panel"] = param["panel"]
        if param["hidewhen"]:
            entry["hidewhen"] = param["hidewhen"]
        if not linkable:
            entry["linkable"] = False
        if param.get("degrees"):
            entry["degrees"] = True
        if param.get("ramp"):
            channel, is_color, keys, basis = param["ramp"]
            entry["ramp"] = {"channel": channel, "color": is_color, "keys": keys,
                             "smooth": basis != "linear"}
            if channel in ("x", "y", "z"):
                # Vector Curves map -1 to 1, Maya curve ramps show 0 to 1.
                entry["ramp"]["signed"] = True
                entry["ramp"]["keys"] = [[p, (v + 1.0) * 0.5] for p, v in keys]
        if socket["name"] in FILENAME_SOCKETS:
            entry["filename"] = True
        if param["help"]:
            entry["help"] = param["help"]
        out_params.append(entry)

    outputs = []
    closure_outputs = [o for o in cycles_node["outputs"] if o["type"] == "closure"]
    # MaterialX names are unique among the inputs and outputs of a node definition, the delegate
    # finds outputs named <name>_out by their name.
    input_names = {s["name"].replace(".", "_").lower() for s in cycles_node["inputs"]}
    for output in cycles_node["outputs"] + blender_layout.extra_outputs(cycles_node):
        maya_type, mtlx_type = TYPES.get(output["type"], ("float", "float"))
        if closure_outputs and output is closure_outputs[0]:
            # Maya connects a material's outColor to the shading group.
            attr = unique("outColor")
        elif kind == "displacement" and not outputs:
            attr = unique("displacement")  # Like Maya's displacement shader.
        else:
            attr = unique("out" + pascal(output["name"]))
        port = output["name"]
        if port.lower() in input_names:
            port += "_out"
        outputs.append({"attr": attr, "socket": output["name"], "port": port,
                        "label": blender_layout.title(output.get("ui_name") or output["name"]),
                        "type": maya_type, "mtlx": mtlx_type})
    if closure_outputs and len(cycles_node["outputs"]) > 1:
        raise RuntimeError("%s: closure nodes with several outputs are not supported" % name)

    node_id = ID_BASE + int(hashlib.md5(name.encode()).hexdigest(), 16) % ID_RANGE
    if node_id in used_ids:
        raise RuntimeError("%s: node id 0x%x is taken by %s" % (name, node_id, used_ids[node_id]))
    used_ids[node_id] = name

    return {
        "name": name,
        "type": "cycles" + pascal(name),
        "id": node_id,
        "label": label,
        "menu": blender_layout.tab_menu(cycles_node, layouts),
        "kind": kind,
        "panels": panels,
        "params": out_params,
        "outputs": outputs,
        # Values of hidden sockets where Blender differs from Cycles.
        "constants": blender_layout.SOCKET_DEFAULTS.get(name, {}),
    }, mtlx_inputs


def displaced(definition):
    """Definition of a surface with an input for the displacement (see the module description)."""
    name = quoteattr("cycles_displaced__" + definition)
    return ["  <nodedef name=%s node=%s inherit=%s>" % (name, name, quoteattr(definition)),
            '    <input name="cycles_displacement" type="vector3" />',
            "  </nodedef>"]


def nodedefs(node, mtlx_inputs):
    """MaterialX node definitions of a Maya node (see the module description)."""
    category = "cycles_" + node["name"]
    inputs = ["    <input name=%s type=%s />" % (quoteattr(n), quoteattr(t))
              for n, t in sorted(mtlx_inputs.items())]
    outputs = node["outputs"]
    variants = [("", [(o["port"], o["mtlx"]) for o in outputs])]
    if node["kind"] in ("surface", "volume"):
        socket = outputs[0]["port"]
        variants = [("", [(socket, "surfaceshader")]), ("__volume", [(socket, "volumeshader")]),
                    ("__BSDF", [(socket, "BSDF")])]
    lines = []
    for suffix, outs in variants:
        lines.append("  <nodedef name=%s node=%s>" % (quoteattr(category + suffix),
                                                       quoteattr(category)))
        lines += inputs
        if node["kind"] == "displacement":
            # The material's displacement method (bump, true, both), read by the delegate:
            # UsdMtlx drops shaders with inputs their definition does not declare.
            lines.append('    <input name="displacement_method" type="string" />')
        lines += ["    <output name=%s type=%s />" % (quoteattr(n), quoteattr(t)) for n, t in outs]
        lines.append("  </nodedef>")
    if node["kind"] in ("surface", "volume"):
        lines += displaced(category)
    return lines


def main(json_path, layouts_path, out_dir):
    with open(json_path) as f:
        cycles_nodes = json.load(f)["nodes"]
    with open(layouts_path) as f:
        layouts = json.load(f)
    problems = []
    used_ids = {}
    nodes = []
    mtlx = ['<?xml version="1.0"?>',
            '<!-- Generated by shader2maya.py: Cycles shader nodes for the maCycles Maya plug-in -->',
            '<materialx version="1.38">']
    for cycles_node in cycles_nodes:
        name = cycles_node["name"]
        if (name.startswith("convert_") or name == "output" or
                name in blender_layout.HIDDEN_NODES):
            continue  # Created by Cycles or the delegate itself.
        node, mtlx_inputs = maya_node(cycles_node, layouts, problems, used_ids)
        nodes.append(node)
        mtlx += nodedefs(node, mtlx_inputs)
    for definition in ("ND_standard_surface_surfaceshader", "ND_open_pbr_surface_surfaceshader"):
        mtlx += displaced(definition)
    mtlx.append("</materialx>")

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "cycles_nodes.json"), "w", newline="\n") as f:
        json.dump({"blender_version": layouts.get("blender_version"), "nodes": nodes}, f,
                  indent=1)
        f.write("\n")
    with open(os.path.join(out_dir, "cycles_nodes.mtlx"), "w", newline="\n") as f:
        f.write("\n".join(mtlx) + "\n")
    for problem in problems:
        print("Layout: " + problem)
    print("Wrote %d Maya Cycles nodes to %s" % (len(nodes), out_dir))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])

/* SPDX-FileCopyrightText: 2026 Devanshu Tak
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "hydra/config.h"
#include "session/output_driver.h"
#include "util/transform.h"
#include "util/types.h"

#include <pxr/base/vt/types.h>

#include <memory>
#include <string>
#include <vector>

CCL_NAMESPACE_BEGIN
class Mesh;
CCL_NAMESPACE_END

HDCYCLES_NAMESPACE_OPEN_SCOPE

/* Names of the bake input passes (HdCyclesSession::SyncAovBindings). */
extern const char *const kBakePrimitivePass;
extern const char *const kBakeDifferentialPass;
extern const char *const kBakeObjectPass;

/* Space of baked normals (Cycles' normal pass is world space). TangentSigned is tangent space
 * in -1..1, as Karma Texture Baker writes Nt. */
enum class BakeNormalSpace { World, Object, Tangent, TangentSigned };

/* Selected to Active: the objects baked from, ray cast from the target (bake.cpp). */
struct BakeSources;

/* The bake render settings that pick what is baked (cycles:bake_*). */
struct BakeSettings {
  /* Prim path of the bake target, empty when not baking. In Maya the DAG path of a mesh shape
   * ("/ball/ballShape"): all its render items, whose prim paths change with the shading. Sources
   * and cage too. */
  std::string object;
  /* Instance of an instanced target: its instanceId (the instance index of its instancer). */
  int instance = 0;
  /* UV primvar of the target the image maps, empty for its default UV map. */
  std::string uvMap;
  /* Selected to Active like Blender's: bakes the surfaces of the source prims (paths, their
   * descendants, or USD collections "/prim.collection:name", separated by spaces) that rays
   * from the target hit, into the target's UV map. */
  bool selectedToActive = false;
  std::string sources;
  /* Rays start at the cage object (same triangles as the target) or at the target pushed out
   * along its normals by the extrusion, and go inwards up to the max ray distance (0: no limit). */
  std::string cage;
  float cageExtrusion = 0.0f;
  float maxRayDistance = 0.0f;
  /* UDIM tile of the image (1001 the UV map's 0..1 square). */
  int udim = 1001;

  bool useSources() const
  {
    return selectedToActive && !sources.empty();
  }
  bool operator==(const BakeSettings &other) const = default;
};

/* A `shift` image filter of Karma Texture Baker (`karma:global:imagefilter`): the Normal Range,
 * Green Up and World Space settings of its N, Nt and P render vars. For the AOVs named, channel i
 * becomes in[swizzle[i]] * scale[i] + offset[i] (the offset times alpha with premultiplied
 * alpha), but in the pixels that are skipColor in all of the first three channels. */
struct BakeShift {
  /* The AOVs named by `aovs` (a list or one name; none when it is empty). Without the key, all
   * AOVs but the IDs and cryptomatte, which a shift would corrupt. */
  std::vector<std::string> aovs;
  bool hasAovs = false;
  int swizzle[3] = {0, 1, 2};
  float scale[3] = {1.0f, 1.0f, 1.0f};
  float offset[3] = {0.0f, 0.0f, 0.0f};
  bool skip = false;
  float skipColor = 0.0f;
  bool premultiplied = false;

  bool operator==(const BakeShift &other) const = default;
};

/* The USD path of a Hydra prim path: Hydra re-roots point instancer prototypes under
 * "ForInstancer<hash>" children (UsdImagingPiPrototypePropagatingSceneIndex), which drops. */
std::string UsdPrimPath(const std::string &path);

/* Whether a mesh prim is (part of) the bake target, or a prototype or render item of it. */
bool IsBakeTarget(const BakeSettings &bake, const std::string &primPath);

/* Whether a prim is a mayaHydra prim at or below a Maya DAG path. */
bool IsMayaPrimOf(const std::string &primPath, const std::string &dagPath);

/* The UVs the host gave for the bake target (HdCyclesSetBakeUVs) into a triangle mesh with these
 * Hydra points, for the bake: as its UV map when it has none, else as an attribute that bakes
 * prefer, unless they are the mesh's UV map. Without host UVs only removes them. */
void ApplyHostBakeUVs(CCL_NS::Mesh *mesh, const PXR_NS::VtVec3fArray &points, bool isBakeTarget);

/* The shift filters of a Karma image filter list (JSON, `[["shift", {...}], ...]`), in order. */
std::vector<BakeShift> ParseBakeShifts(const std::string &imageFilters);

/* Applies the shift filters naming the AOV to its pixels, in order. A cryptomatte AOV only gets
 * the filters that name it. */
void ApplyBakeShifts(const std::vector<BakeShift> &shifts,
                     const std::string &aov,
                     bool isCryptomatte,
                     float *pixels,
                     size_t numPixels,
                     int channels);

/* The bake target's triangles, three corners each, copied from the Cycles mesh while the scene
 * is locked: the output driver reads them while Cycles renders, without the scene lock (which
 * Hydra holds while it resets the session, and so waits for the render to stop).
 * shortcut: about 150 bytes per triangle; share the mesh data if large bake targets need it. */
struct BakeMesh {
  /* An object of the target: one, or the render items of a Maya shape (one per material), whose
   * triangles follow each other below. */
  struct Part {
    int objectIndex = 0; /* Device index of the object. */
    size_t firstTriangle = 0;
    CCL_NS::Transform tfm = CCL_NS::transform_identity();
    CCL_NS::Transform inverseTfm = CCL_NS::transform_identity();
    bool transformApplied = false;
    bool tangents = false; /* Has MikkTSpace tangents. */
  };
  std::vector<Part> parts;
  size_t numTriangles = 0;
  std::vector<CCL_NS::float2> uv;
  std::vector<CCL_NS::float3> P;
  std::vector<CCL_NS::float3> N;       /* Shading normals, the faces' own where flat. */
  std::vector<CCL_NS::float3> tangent; /* MikkTSpace tangents and signs, when Cycles has them. */
  std::vector<float> sign;
  /* Selected to Active, null otherwise. */
  std::shared_ptr<const BakeSources> sources;
  /* Device object and triangle counts when copied: a copy reused after the device scene changed
   * has other object indices (BakeMeshCurrent). */
  size_t deviceObjects = 0;
  size_t deviceTriangles = 0;

  bool valid() const
  {
    return numTriangles > 0;
  }
  const Part &PartOf(const size_t triangle) const
  {
    size_t p = parts.size() - 1;
    while (p > 0 && parts[p].firstTriangle > triangle) {
      --p;
    }
    return parts[p];
  }
};

/* Texture baking like Blender's: the image is the UV space of the bake target mesh (the object of
 * that prim and instance), each pixel a point on the triangle that covers it in the bake UV map.
 * Copies the target's data (empty when it has no triangles or UVs), and with Selected to Active
 * builds a ray tracing BVH of the source prims (`sourcePrims`, the resolved bake sources), or
 * reuses `previousSources` when built from the same settings, prims and scene state version
 * (`sourcesVersion`). Needs the scene lock. */
BakeMesh SnapshotBakeMesh(CCL_NS::Scene *scene,
                          const BakeSettings &bake,
                          const std::vector<std::string> &sourcePrims,
                          unsigned int sourcesVersion,
                          const std::shared_ptr<const BakeSources> &previousSources);

/* Whether the object indices of the copy are those of the device scene rendered now. Reads the
 * device scene, which the session thread (the output driver's) updates. */
bool BakeMeshCurrent(const BakeMesh &mesh, const CCL_NS::Scene *scene);

/* Writes Cycles' bake primitive, differential and object passes of a tile (all empty for an
 * invalid snapshot): the target's surface, or with Selected to Active the source surface each
 * pixel's ray hits. */
bool FillBakeTile(const BakeMesh &mesh, const CCL_NS::OutputDriver::Tile &tile);

/* Pixels of the tile inside the UV islands (1), from its bake primitive pass. Empty when the
 * tile has no bake passes. */
std::vector<unsigned char> BakeCoverage(const CCL_NS::OutputDriver::Tile &tile);

/* Blender's Extend bake margin: fills the pixels outside the UV islands up to `margin` pixels
 * away with the average of their filled neighbors, one ring per step. */
void ExtendBakeMargin(float *pixels,
                      int width,
                      int height,
                      int channels,
                      std::vector<unsigned char> coverage,
                      int margin);

/* Baked normals in object space or tangent space (a normal map: tangent, bitangent and normal
 * mapped from -1..1 to 0..1, the tangent along the UV map's U direction, the bitangent along
 * V). Pixels outside the UV islands are left as they are. */
void ConvertBakeNormals(const BakeMesh &mesh,
                        const CCL_NS::OutputDriver::Tile &tile,
                        float *pixels,
                        int channels,
                        BakeNormalSpace space);

/* Makes the mesh object of the prim and instance the bake target (none for an empty name), or the
 * objects of a Maya shape. */
void SetBakeTarget(CCL_NS::Scene *scene, const BakeSettings &bake);

HDCYCLES_NAMESPACE_CLOSE_SCOPE

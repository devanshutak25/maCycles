/* SPDX-FileCopyrightText: 2026 Devanshu Tak
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "hydra/maya_scene_index.h"

#include <atomic>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <unordered_map>

#include <pxr/base/arch/export.h>
#include <pxr/base/gf/vec3f.h>
#include <pxr/base/js/json.h>
#include <pxr/base/tf/staticTokens.h>
#include <pxr/base/tf/stringUtils.h>
#include <pxr/imaging/hd/lightSchema.h>
#include <pxr/imaging/hd/materialSchema.h>
#include <pxr/imaging/hd/overlayContainerDataSource.h>
#include <pxr/imaging/hd/primvarSchema.h>
#include <pxr/imaging/hd/primvarsSchema.h>
#include <pxr/imaging/hd/retainedDataSource.h>
#include <pxr/imaging/hd/sceneIndexPrimView.h>
#include <pxr/imaging/hd/tokens.h>

HDCYCLES_NAMESPACE_OPEN_SCOPE

// clang-format off
TF_DEFINE_PRIVATE_TOKENS(_tokens,
    (rprims)
    (sprims)
);
// clang-format on

namespace {

/* Prim overrides of HdCyclesSetPrimOverrides(), by Maya DAG path: the light inputs for lights and
 * the constant primvars for other prims, each as the container to overlay on the prim. */
struct PrimOverride {
  HdContainerDataSourceHandle light;
  HdContainerDataSourceHandle primvars;
  TfTokenVector primvarNames; /* To dirty only these primvars, not the points. */
  std::string json;           /* To find the changed entries. */
};
using PrimOverrideMap = std::unordered_map<SdfPath, PrimOverride, SdfPath::Hash>;

std::shared_ptr<const PrimOverrideMap> primOverrides;
std::mutex primOverridesMutex;
/* Without overrides GetPrim() takes no lock. */
std::atomic<bool> hasPrimOverrides{false};
std::mutex sceneIndicesMutex;
std::set<HdCyclesMayaSceneIndex *> sceneIndices;

std::shared_ptr<const PrimOverrideMap> PrimOverrides()
{
  if (!hasPrimOverrides) {
    return nullptr;
  }
  const std::lock_guard<std::mutex> lock(primOverridesMutex);
  return primOverrides;
}

/* A typed data source, as the delegate reads values with GetTypedValue and Hd*DataSource::Cast:
 * reals as float, arrays of 3 numbers as GfVec3f. Null for other values. */
HdSampledDataSourceHandle OverrideValue(const JsValue &value)
{
  if (value.IsBool()) {
    return HdRetainedTypedSampledDataSource<bool>::New(value.GetBool());
  }
  if (value.IsInt()) {
    return HdRetainedTypedSampledDataSource<int>::New(int(value.GetInt()));
  }
  if (value.IsReal()) {
    return HdRetainedTypedSampledDataSource<float>::New(float(value.GetReal()));
  }
  if (value.IsString()) {
    return HdRetainedTypedSampledDataSource<std::string>::New(value.GetString());
  }
  if (value.IsArray() && value.GetJsArray().size() == 3) {
    GfVec3f vec;
    for (int i = 0; i < 3; ++i) {
      const JsValue &element = value.GetJsArray()[i];
      if (!element.IsReal() && !element.IsInt()) {
        return nullptr;
      }
      vec[i] = float(element.IsReal() ? element.GetReal() : double(element.GetInt()));
    }
    return HdRetainedTypedSampledDataSource<GfVec3f>::New(vec);
  }
  return nullptr;
}

/* One entry: "primvars:<name>" keys are constant primvars, the others light inputs. */
PrimOverride MakePrimOverride(const JsObject &settings)
{
  TfTokenVector lightNames, primvarNames;
  std::vector<HdDataSourceBaseHandle> lightValues, primvarValues;
  static const std::string primvarsPrefix = "primvars:";
  for (const auto &[key, value] : settings) {
    const HdSampledDataSourceHandle ds = OverrideValue(value);
    if (!ds) {
      TF_WARN("Cycles prim override %s: unsupported value", key.c_str());
      continue;
    }
    if (TfStringStartsWith(key, primvarsPrefix)) {
      primvarNames.emplace_back(key.substr(primvarsPrefix.size()));
      primvarValues.push_back(
          HdPrimvarSchema::Builder()
              .SetPrimvarValue(ds)
              .SetInterpolation(
                  HdPrimvarSchema::BuildInterpolationDataSource(HdPrimvarSchemaTokens->constant))
              .Build());
    }
    else {
      lightNames.emplace_back(key);
      lightValues.push_back(ds);
    }
  }
  PrimOverride entry;
  if (!lightNames.empty()) {
    const HdDataSourceBaseHandle light = HdRetainedContainerDataSource::New(
        lightNames.size(), lightNames.data(), lightValues.data());
    entry.light = HdRetainedContainerDataSource::New(HdLightSchema::GetSchemaToken(), light);
  }
  if (!primvarNames.empty()) {
    const HdDataSourceBaseHandle primvars = HdRetainedContainerDataSource::New(
        primvarNames.size(), primvarNames.data(), primvarValues.data());
    entry.primvars = HdRetainedContainerDataSource::New(HdPrimvarsSchema::GetSchemaToken(),
                                                        primvars);
  }
  entry.primvarNames = std::move(primvarNames);
  return entry;
}

}  // namespace

SdfPath MayaHydraDagPath(const SdfPath &primPath)
{
  const size_t count = primPath.GetPathElementCount();
  if (count < 3 || !primPath.IsPrimPath()) {
    return SdfPath();
  }
  SdfPath kind = primPath;
  for (size_t i = count; i > 2; --i) {
    kind = kind.GetParentPath();
  }
  if (kind.GetNameToken() != _tokens->rprims && kind.GetNameToken() != _tokens->sprims) {
    return SdfPath();
  }
  return primPath.ReplacePrefix(kind, SdfPath::AbsoluteRootPath());
}

bool IsMayaPrimOf(const std::string &primPath, const std::string &dagPath)
{
  /* "/<delegate>/rprims<DAG path>/<render item>" */
  static const std::string kind = "/" + _tokens->rprims.GetString();
  const size_t at = primPath.find('/', 1);
  if (dagPath.empty() || at == std::string::npos || primPath.compare(at, kind.size(), kind) != 0) {
    return false;
  }
  const size_t begin = at + kind.size();
  const size_t end = begin + dagPath.size();
  return primPath.compare(begin, dagPath.size(), dagPath) == 0 &&
         (primPath.size() == end || primPath[end] == '/');
}

HdCyclesMayaSceneIndexRefPtr HdCyclesMayaSceneIndex::New(
    const HdSceneIndexBaseRefPtr &inputSceneIndex)
{
  return TfCreateRefPtr(new HdCyclesMayaSceneIndex(inputSceneIndex));
}

HdCyclesMayaSceneIndex::HdCyclesMayaSceneIndex(const HdSceneIndexBaseRefPtr &inputSceneIndex)
    : HdSingleInputFilteringSceneIndexBase(inputSceneIndex)
{
  const std::lock_guard<std::mutex> lock(sceneIndicesMutex);
  sceneIndices.insert(this);
}

HdCyclesMayaSceneIndex::~HdCyclesMayaSceneIndex()
{
  const std::lock_guard<std::mutex> lock(sceneIndicesMutex);
  sceneIndices.erase(this);
}

HdSceneIndexPrim HdCyclesMayaSceneIndex::GetPrim(const SdfPath &primPath) const
{
  HdSceneIndexPrim prim = _GetInputSceneIndex()->GetPrim(primPath);
  const std::shared_ptr<const PrimOverrideMap> overrides = PrimOverrides();
  if (!overrides || overrides->empty() || !prim.dataSource) {
    return prim;
  }
  const SdfPath dagPath = MayaHydraDagPath(primPath);
  if (dagPath.IsEmpty()) {
    return prim;
  }
  /* The prim's own entry and those of its DAG parents, the nearest wins: Maya groups pass their
   * settings down. Lights take the light inputs, the others the primvars (light inputs on a mesh
   * would make it a geometry light). */
  const bool isLight = HdPrimTypeIsLight(prim.primType);
  std::vector<HdContainerDataSourceHandle> layers;
  for (SdfPath path = dagPath; !path.IsAbsoluteRootPath(); path = path.GetParentPath()) {
    const auto it = overrides->find(path);
    if (it != overrides->end()) {
      if (const HdContainerDataSourceHandle &ds = isLight ? it->second.light :
                                                            it->second.primvars)
      {
        layers.push_back(ds);
      }
    }
  }
  if (!layers.empty()) {
    layers.push_back(prim.dataSource);
    prim.dataSource = HdOverlayContainerDataSource::New(layers.size(), layers.data());
  }
  return prim;
}

void HdCyclesMayaSceneIndex::ResyncMayaPaths(const std::vector<MayaPathResync> &dagPaths)
{
  if (dagPaths.empty()) {
    return;
  }
  const std::lock_guard<std::mutex> lock(sceneIndicesMutex);
  for (HdCyclesMayaSceneIndex *sceneIndex : sceneIndices) {
    const HdSceneIndexBaseRefPtr &input = sceneIndex->_GetInputSceneIndex();
    HdSceneIndexObserver::DirtiedPrimEntries entries;
    /* "/<delegate>/rprims" and "/<delegate>/sprims" of each mayaHydra scene. */
    for (const SdfPath &delegate : input->GetChildPrimPaths(SdfPath::AbsoluteRootPath())) {
      for (const TfToken &kind : {_tokens->rprims, _tokens->sprims}) {
        const SdfPath root = delegate.AppendChild(kind);
        for (const MayaPathResync &resync : dagPaths) {
          const SdfPath path = resync.dagPath.ReplacePrefix(SdfPath::AbsoluteRootPath(), root);
          for (const SdfPath &primPath : HdSceneIndexPrimView(input, path)) {
            const TfToken primType = input->GetPrim(primPath).primType;
            if (primType.IsEmpty()) {
              continue;
            }
            if (HdPrimTypeIsLight(primType)) {
              entries.emplace_back(primPath, HdLightSchema::GetDefaultLocator());
            }
            else if (!resync.primvars.IsEmpty()) {
              entries.emplace_back(primPath, resync.primvars);
            }
          }
        }
      }
    }
    if (!entries.empty()) {
      sceneIndex->_SendPrimsDirtied(entries);
    }
  }
}

SdfPathVector HdCyclesMayaSceneIndex::GetChildPrimPaths(const SdfPath &primPath) const
{
  return _GetInputSceneIndex()->GetChildPrimPaths(primPath);
}

void HdCyclesMayaSceneIndex::_PrimsAdded(const HdSceneIndexBase & /*sender*/,
                                         const HdSceneIndexObserver::AddedPrimEntries &entries)
{
  _SendPrimsAdded(entries);
}

void HdCyclesMayaSceneIndex::_PrimsRemoved(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::RemovedPrimEntries &entries)
{
  _SendPrimsRemoved(entries);
}

void HdCyclesMayaSceneIndex::_PrimsDirtied(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::DirtiedPrimEntries &entries)
{
#if PXR_VERSION >= 2511
  /* mayaHydra 0.8 dirties an edited material before Maya updates its shader: the sync reads the
   * previous values (Hydra Storm shows them too). Its second notice, once they are there, names
   * all primvars instead (a selection: single ones). */
  std::optional<HdSceneIndexObserver::DirtiedPrimEntries> mapped;
  for (size_t i = 0; i < entries.size(); ++i) {
    const HdDataSourceLocatorSet &locators = entries[i].dirtyLocators;
    if (locators.Contains(HdPrimvarsSchema::GetDefaultLocator()) &&
        !locators.Intersects(HdMaterialSchema::GetDefaultLocator()) &&
        _GetInputSceneIndex()->GetPrim(entries[i].primPath).primType == HdPrimTypeTokens->material)
    {
      if (!mapped) {
        mapped = entries;
      }
      (*mapped)[i].dirtyLocators.insert(HdMaterialSchema::GetDefaultLocator());
    }
  }
  _SendPrimsDirtied(mapped ? *mapped : entries);
#else
  _SendPrimsDirtied(entries);
#endif
}

HDCYCLES_NAMESPACE_CLOSE_SCOPE

/* Light inputs and primvars for the prims of hosts that cannot author them (mayaHydra's Maya
 * lights and meshes), for every Cycles render delegate of the process. `json` is an object of Maya
 * DAG paths ("|" as "/", like mayaHydra's prim paths) to objects of settings: "primvars:<name>"
 * keys are constant primvars (cycles:object:*), the others light inputs (inputs:cycles:light:*,
 * shadow:color, diffuse...). Values: bool, int, real (float), string, [r, g, b] (GfVec3f). An
 * entry also applies to the DAG children, whose own entries win. Replaces the previous overrides
 * and dirties the prims of the changed entries: call it on the drawing thread between draws.
 * Returns the number of changed entries, -1 for invalid JSON (the overrides stay). */
extern "C" ARCH_EXPORT int HdCyclesSetPrimOverrides(const char *json)
{
  using namespace HD_CYCLES_NS;
  JsParseError error;
  const JsValue root = JsParseString(json ? json : "{}", &error);
  if (!root.IsObject()) {
    TF_WARN("HdCyclesSetPrimOverrides: invalid JSON at line %u column %u: %s",
            error.line,
            error.column,
            error.reason.c_str());
    return -1;
  }
  auto overrides = std::make_shared<PrimOverrideMap>();
  for (const auto &[key, settings] : root.GetJsObject()) {
    const SdfPath path = SdfPath::IsValidPathString(key) ? SdfPath(key) : SdfPath();
    if (!settings.IsObject() || !path.IsAbsolutePath() || !path.IsPrimPath()) {
      TF_WARN("HdCyclesSetPrimOverrides: skipping %s", key.c_str());
      continue;
    }
    PrimOverride entry = MakePrimOverride(settings.GetJsObject());
    entry.json = JsWriteToString(settings);
    (*overrides)[path] = std::move(entry);
  }

  /* The changed entries, with the primvars they had or have. */
  const std::shared_ptr<const PrimOverrideMap> previous = PrimOverrides();
  std::vector<HdCyclesMayaSceneIndex::MayaPathResync> changed;
  const auto addChanged = [&](const SdfPath &path, const PrimOverride *a, const PrimOverride *b) {
    HdDataSourceLocatorSet primvars;
    for (const PrimOverride *entry : {a, b}) {
      for (const TfToken &name : entry ? entry->primvarNames : TfTokenVector()) {
        primvars.insert(HdPrimvarsSchema::GetDefaultLocator().Append(name));
      }
    }
    changed.push_back({path, std::move(primvars)});
  };
  for (const auto &[path, entry] : *overrides) {
    const auto it = previous ? previous->find(path) : PrimOverrideMap::const_iterator();
    if (!previous || it == previous->end()) {
      addChanged(path, &entry, nullptr);
    }
    else if (it->second.json != entry.json) {
      addChanged(path, &entry, &it->second);
    }
  }
  if (previous) {
    for (const auto &[path, entry] : *previous) {
      if (overrides->find(path) == overrides->end()) {
        addChanged(path, &entry, nullptr);
      }
    }
  }
  {
    const std::lock_guard<std::mutex> lock(primOverridesMutex);
    hasPrimOverrides = !overrides->empty();
    primOverrides = std::move(overrides);
  }
  HdCyclesMayaSceneIndex::ResyncMayaPaths(changed);
  return int(changed.size());
}

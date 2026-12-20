/* SPDX-FileCopyrightText: 2026 Devanshu Tak
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "hydra/resync_scene_index.h"
#include "hydra/mesh_light.h"
#include "hydra/util.h"

#include <algorithm>
#include <mutex>
#include <optional>
#include <set>

#include <pxr/base/arch/export.h>
#include <pxr/base/gf/vec3f.h>
#include <pxr/base/js/json.h>
#include <pxr/base/tf/stringUtils.h>
#include <pxr/imaging/hd/cameraSchema.h>
#include <pxr/imaging/hd/lightSchema.h>
#include <pxr/imaging/hd/materialBindingsSchema.h>
#include <pxr/imaging/hd/materialSchema.h>
#include <pxr/imaging/hd/overlayContainerDataSource.h>
#include <pxr/imaging/hd/sceneIndexPrimView.h>
#include <pxr/imaging/hd/primvarSchema.h>
#include <pxr/imaging/hd/primvarsSchema.h>
#include <pxr/imaging/hd/retainedDataSource.h>
#include <pxr/imaging/hd/sceneGlobalsSchema.h>
#include <pxr/imaging/hd/tokens.h>
#include <pxr/imaging/hd/volumeFieldBindingSchema.h>
#include <pxr/imaging/hd/volumeFieldSchema.h>
#include <pxr/imaging/hdsi/renderSettingsFilteringSceneIndex.h>
#include <pxr/imaging/hdsi/velocityMotionResolvingSceneIndex.h>

HDCYCLES_NAMESPACE_OPEN_SCOPE

namespace {

/* Karma's Velocity Blur of geometry and of the instances of point instancers (Render Geometry
 * Settings LOP), as the velocity motion mode of HdsiVelocityMotionResolvingSceneIndex. */
const TfToken &VelocityBlurPrimvar(const TfToken &primType)
{
  static const TfToken vblur("karma:object:vblur");
  static const TfToken instanceVblur("karma:object:instance_vblur");
  return primType == HdPrimTypeTokens->instancer ? instanceVblur : vblur;
}

HdContainerDataSourceHandle VelocityMotionMode(const HdSceneIndexPrim &prim)
{
  const HdSampledDataSourceHandle ds = HdPrimvarsSchema::GetFromParent(prim.dataSource)
                                           .GetPrimvar(VelocityBlurPrimvar(prim.primType))
                                           .GetPrimvarValue();
  const int mode = ds ? VelocityBlurMode(ds->GetValue(0.0f)) : -1;
  if (mode < 0) {
    return nullptr;
  }
  /* Karma without velocity blur interpolates the time samples, Velocity Blur ignores the
   * accelerations. */
  const TfToken &token = mode == 0 ? HdsiVelocityMotionResolvingSceneIndexTokens->ignore :
                         mode == 1 ? HdsiVelocityMotionResolvingSceneIndexTokens->noAcceleration :
                                     HdsiVelocityMotionResolvingSceneIndexTokens->enable;
  const HdTokenDataSourceHandle tokenDs = HdRetainedTypedSampledDataSource<TfToken>::New(token);
  const TfToken &name = HdsiVelocityMotionResolvingSceneIndexTokens->velocityMotionMode;
  /* shortcut: authored both as a constant primvar and as a prim-level data source, the header
   * does not say which one the scene index reads; drop the unused one once tested. */
  return HdRetainedContainerDataSource::New(
      HdPrimvarsSchema::GetSchemaToken(),
      HdRetainedContainerDataSource::New(
          name,
          HdPrimvarSchema::Builder()
              .SetPrimvarValue(tokenDs)
              .SetInterpolation(
                  HdPrimvarSchema::BuildInterpolationDataSource(HdPrimvarSchemaTokens->constant))
              .Build()),
      name,
      tokenDs);
}

/* Sets the frame rate in the scene globals of the root prim to the render delegate's, and the
 * velocity motion mode of prims with Karma's Velocity Blur. */
class SceneGlobalsSceneIndex final : public HdSingleInputFilteringSceneIndexBase {
 public:
  static TfRefPtr<SceneGlobalsSceneIndex> New(
      const HdSceneIndexBaseRefPtr &inputSceneIndex,
      std::shared_ptr<const std::atomic<double>> timeCodesPerSecond)
  {
    return TfCreateRefPtr(
        new SceneGlobalsSceneIndex(inputSceneIndex, std::move(timeCodesPerSecond)));
  }

  HdSceneIndexPrim GetPrim(const SdfPath &primPath) const override
  {
    HdSceneIndexPrim prim = _GetInputSceneIndex()->GetPrim(primPath);
    const double timeCodesPerSecond = *_timeCodesPerSecond;
    if (primPath.IsAbsoluteRootPath() && timeCodesPerSecond > 0.0) {
      prim.dataSource = HdOverlayContainerDataSource::OverlayedContainerDataSources(
          HdRetainedContainerDataSource::New(
              HdSceneGlobalsSchema::GetSchemaToken(),
              HdSceneGlobalsSchema::Builder()
                  .SetTimeCodesPerSecond(
                      HdRetainedTypedSampledDataSource<double>::New(timeCodesPerSecond))
                  .Build()),
          prim.dataSource);
    }
    if (const HdContainerDataSourceHandle mode = VelocityMotionMode(prim)) {
      prim.dataSource = HdOverlayContainerDataSource::OverlayedContainerDataSources(
          mode, prim.dataSource);
    }
    return prim;
  }

  SdfPathVector GetChildPrimPaths(const SdfPath &primPath) const override
  {
    return _GetInputSceneIndex()->GetChildPrimPaths(primPath);
  }

 protected:
  SceneGlobalsSceneIndex(const HdSceneIndexBaseRefPtr &inputSceneIndex,
                         std::shared_ptr<const std::atomic<double>> timeCodesPerSecond)
      : HdSingleInputFilteringSceneIndexBase(inputSceneIndex),
        _timeCodesPerSecond(std::move(timeCodesPerSecond))
  {
  }

  void _PrimsAdded(const HdSceneIndexBase & /*sender*/,
                   const HdSceneIndexObserver::AddedPrimEntries &entries) override
  {
    _SendPrimsAdded(entries);
  }

  void _PrimsRemoved(const HdSceneIndexBase & /*sender*/,
                     const HdSceneIndexObserver::RemovedPrimEntries &entries) override
  {
    _SendPrimsRemoved(entries);
  }

  void _PrimsDirtied(const HdSceneIndexBase & /*sender*/,
                     const HdSceneIndexObserver::DirtiedPrimEntries &entries) override
  {
    /* A changed Velocity Blur changes the velocity motion mode. */
    static const HdDataSourceLocator modeLocator = HdPrimvarsSchema::GetDefaultLocator().Append(
        HdsiVelocityMotionResolvingSceneIndexTokens->velocityMotionMode);
    std::optional<HdSceneIndexObserver::DirtiedPrimEntries> mapped;
    for (size_t i = 0; i < entries.size(); ++i) {
      const HdDataSourceLocatorSet &locators = entries[i].dirtyLocators;
      for (const TfToken &primType : {HdPrimTypeTokens->mesh, HdPrimTypeTokens->instancer}) {
        if (locators.Intersects(
                HdPrimvarsSchema::GetDefaultLocator().Append(VelocityBlurPrimvar(primType))))
        {
          if (!mapped) {
            mapped = entries;
          }
          (*mapped)[i].dirtyLocators.insert(modeLocator);
          (*mapped)[i].dirtyLocators.insert(HdDataSourceLocator(
              HdsiVelocityMotionResolvingSceneIndexTokens->velocityMotionMode));
        }
      }
    }
    _SendPrimsDirtied(mapped ? *mapped : entries);
  }

 private:
  std::shared_ptr<const std::atomic<double>> _timeCodesPerSecond;
};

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
/* Without overrides (hosts other than Maya) GetPrim() takes no lock. */
std::atomic<bool> hasPrimOverrides{false};
std::mutex sceneIndicesMutex;
std::set<HdCyclesResyncSceneIndex *> sceneIndices;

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
  static const TfToken rprims("rprims"), sprims("sprims");
  if (kind.GetNameToken() != rprims && kind.GetNameToken() != sprims) {
    return SdfPath();
  }
  return primPath.ReplacePrefix(kind, SdfPath::AbsoluteRootPath());
}

HdCyclesResyncSceneIndexRefPtr HdCyclesResyncSceneIndex::New(
    const HdSceneIndexBaseRefPtr &inputSceneIndex)
{
  auto timeCodesPerSecond = std::make_shared<std::atomic<double>>(0.0);
  return TfCreateRefPtr(new HdCyclesResyncSceneIndex(
      HdsiVelocityMotionResolvingSceneIndex::New(HdsiRenderSettingsFilteringSceneIndex::New(
          SceneGlobalsSceneIndex::New(inputSceneIndex, timeCodesPerSecond), nullptr)),
      timeCodesPerSecond));
}

HdCyclesResyncSceneIndex::HdCyclesResyncSceneIndex(
    const HdSceneIndexBaseRefPtr &inputSceneIndex,
    std::shared_ptr<std::atomic<double>> timeCodesPerSecond)
    : HdSingleInputFilteringSceneIndexBase(inputSceneIndex),
      _timeCodesPerSecond(std::move(timeCodesPerSecond))
{
  const std::lock_guard<std::mutex> lock(sceneIndicesMutex);
  sceneIndices.insert(this);
}

HdCyclesResyncSceneIndex::~HdCyclesResyncSceneIndex()
{
  const std::lock_guard<std::mutex> lock(sceneIndicesMutex);
  sceneIndices.erase(this);
}

void HdCyclesResyncSceneIndex::SetTimeCodesPerSecond(const double timeCodesPerSecond)
{
  *_timeCodesPerSecond = timeCodesPerSecond;
}

HdSceneIndexPrim HdCyclesResyncSceneIndex::GetPrim(const SdfPath &primPath) const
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

void HdCyclesResyncSceneIndex::ResyncMayaPaths(const std::vector<MayaPathResync> &dagPaths)
{
  if (dagPaths.empty()) {
    return;
  }
  static const TfToken rprims("rprims"), sprims("sprims");
  const std::lock_guard<std::mutex> lock(sceneIndicesMutex);
  for (HdCyclesResyncSceneIndex *sceneIndex : sceneIndices) {
    const HdSceneIndexBaseRefPtr &input = sceneIndex->_GetInputSceneIndex();
    HdSceneIndexObserver::DirtiedPrimEntries entries;
    /* "/<delegate>/rprims" and "/<delegate>/sprims" of each mayaHydra scene. */
    for (const SdfPath &delegate : input->GetChildPrimPaths(SdfPath::AbsoluteRootPath())) {
      for (const TfToken &kind : {rprims, sprims}) {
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

SdfPathVector HdCyclesResyncSceneIndex::GetChildPrimPaths(const SdfPath &primPath) const
{
  return _GetInputSceneIndex()->GetChildPrimPaths(primPath);
}

void HdCyclesResyncSceneIndex::Resync(const HdSceneIndexObserver::DirtiedPrimEntries &entries)
{
  _SendPrimsDirtied(entries);
}

void HdCyclesResyncSceneIndex::UpdateLightFilters(const SdfPath &light)
{
  SetDependencies(_lightFilters,
                  light,
                  LightFilterPaths(HdLightSchema::GetFromParent(
                                       _GetInputSceneIndex()->GetPrim(light).dataSource)
                                       .GetContainer()));
}

void HdCyclesResyncSceneIndex::UpdateVolumeFields(const SdfPath &volume)
{
  const HdVolumeFieldBindingSchema bindings = HdVolumeFieldBindingSchema::GetFromParent(
      _GetInputSceneIndex()->GetPrim(volume).dataSource);
  SdfPathVector fields;
  for (const TfToken &name : bindings.GetVolumeFieldBindingNames()) {
    if (const HdPathDataSourceHandle path = bindings.GetVolumeFieldBinding(name)) {
      fields.push_back(path->GetTypedValue(0.0f));
    }
  }
  SetDependencies(_volumeFields, volume, std::move(fields));
}

void HdCyclesResyncSceneIndex::SetDependencies(PathMap &dependencies,
                                               const SdfPath &user,
                                               SdfPathVector paths)
{
  const auto it = dependencies.find(user);
  if (paths.empty()) {
    if (it != dependencies.end()) {
      dependencies.erase(it);
      _usersValid = false;
    }
  }
  else if (it == dependencies.end() || it->second != paths) {
    dependencies[user] = std::move(paths);
    _usersValid = false;
  }
}

const HdCyclesResyncSceneIndex::EntriesMap &HdCyclesResyncSceneIndex::Users()
{
  if (!_usersValid) {
    _users.clear();
    for (const auto &[light, filters] : _lightFilters) {
      for (const SdfPath &filter : filters) {
        _users[filter].emplace_back(light, HdLightSchema::GetDefaultLocator());
      }
    }
    for (const auto &[volume, fields] : _volumeFields) {
      for (const SdfPath &field : fields) {
        _users[field].emplace_back(volume, HdVolumeFieldBindingSchema::GetDefaultLocator());
      }
    }
    _usersValid = true;
  }
  return _users;
}

void HdCyclesResyncSceneIndex::_PrimsAdded(const HdSceneIndexBase & /*sender*/,
                                           const HdSceneIndexObserver::AddedPrimEntries &entries)
{
  /* The lights and volumes first, so a batch of interleaved lights and filters rebuilds the users
   * of the filters once. */
  for (const HdSceneIndexObserver::AddedPrimEntry &entry : entries) {
    if (HdPrimTypeIsLight(entry.primType)) {
      UpdateLightFilters(entry.primPath);
    }
    else if (_lightFilters.erase(entry.primPath)) {
      _usersValid = false;
    }
    if (entry.primType == HdPrimTypeTokens->volume) {
      UpdateVolumeFields(entry.primPath);
    }
    else if (_volumeFields.erase(entry.primPath)) {
      _usersValid = false;
    }
  }
  /* The lights of a filter added at a path sync again, whatever its type now: it may replace a
   * removed filter, or a prim retyped to or from a light filter. The same for the volumes of a
   * field. */
  HdSceneIndexObserver::DirtiedPrimEntries dirtied;
  const EntriesMap &users = Users();
  if (!users.empty()) {
    for (const HdSceneIndexObserver::AddedPrimEntry &entry : entries) {
      const auto it = users.find(entry.primPath);
      if (it != users.end()) {
        dirtied.insert(dirtied.end(), it->second.begin(), it->second.end());
      }
    }
  }
  _SendPrimsAdded(entries);
  if (!dirtied.empty()) {
    _SendPrimsDirtied(dirtied);
  }
}

void HdCyclesResyncSceneIndex::_PrimsRemoved(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::RemovedPrimEntries &entries)
{
  /* Removed lights and volumes are forgotten, the remaining users of removed light filters and
   * fields sync again. */
  for (PathMap *dependencies : {&_lightFilters, &_volumeFields}) {
    for (const HdSceneIndexObserver::RemovedPrimEntry &entry : entries) {
      for (auto it = dependencies->begin(); it != dependencies->end();) {
        if (it->first.HasPrefix(entry.primPath)) {
          it = dependencies->erase(it);
          _usersValid = false;
        }
        else {
          ++it;
        }
      }
    }
  }
  HdSceneIndexObserver::DirtiedPrimEntries dirtied;
  for (const auto &[dependency, users] : Users()) {
    for (const HdSceneIndexObserver::RemovedPrimEntry &entry : entries) {
      if (dependency.HasPrefix(entry.primPath)) {
        dirtied.insert(dirtied.end(), users.begin(), users.end());
        break;
      }
    }
  }
  _SendPrimsRemoved(entries);
  if (!dirtied.empty()) {
    _SendPrimsDirtied(dirtied);
  }
}

/* True for a locator of a Cycles camera setting ("primvars:cycles:camera:<setting>"). */
static bool IsCameraSettingLocator(const HdDataSourceLocator &locator)
{
  return locator.GetElementCount() >= 2 &&
         locator.GetFirstElement() == HdPrimvarsSchema::GetSchemaToken() &&
         TfStringStartsWith(locator.GetElement(1).GetString(), "cycles:camera:");
}

void HdCyclesResyncSceneIndex::_PrimsDirtied(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::DirtiedPrimEntries &entries)
{
  /* Hydra maps no primvar of a camera to its dirty bits: dirty its parameters for the Cycles
   * camera settings, so HdCyclesCamera::Sync reads them again. */
  std::optional<HdSceneIndexObserver::DirtiedPrimEntries> mapped;
  for (size_t i = 0; i < entries.size(); ++i) {
    const HdDataSourceLocatorSet &locators = entries[i].dirtyLocators;
#if defined(WITH_HYDRA_MAYA) && PXR_VERSION >= 2511
    /* mayaHydra 0.8 dirties an edited material before Maya updates its shader: the sync reads the
     * previous values (Hydra Storm shows them too). Its second notice, once they are there, names
     * all primvars instead (a selection: single ones). */
    if (locators.Contains(HdPrimvarsSchema::GetDefaultLocator()) &&
        !locators.Intersects(HdMaterialSchema::GetDefaultLocator()) &&
        _GetInputSceneIndex()->GetPrim(entries[i].primPath).primType == HdPrimTypeTokens->material)
    {
      if (!mapped) {
        mapped = entries;
      }
      (*mapped)[i].dirtyLocators.insert(HdMaterialSchema::GetDefaultLocator());
    }
#endif
    /* Nor light filters to their lights: dirty the lights for any change of a filter (its
     * material network, or another locator its adapter reports). */
    if (locators.Intersects(HdLightSchema::GetDefaultLocator())) {
      UpdateLightFilters(entries[i].primPath);
    }
    /* Nor fields to their volumes: only a change of the grid they name. A field also moves with
     * its volume, which needs no other grid then. */
    if (locators.Intersects(HdVolumeFieldBindingSchema::GetDefaultLocator())) {
      UpdateVolumeFields(entries[i].primPath);
    }
    const EntriesMap &users = Users();
    if (const auto it = users.find(entries[i].primPath); it != users.end()) {
      const bool gridChanged = locators.Intersects(HdVolumeFieldSchema::GetDefaultLocator());
      for (const HdSceneIndexObserver::DirtiedPrimEntry &user : it->second) {
        if (gridChanged || user.dirtyLocators.Contains(HdLightSchema::GetDefaultLocator())) {
          if (!mapped) {
            mapped = entries;
          }
          mapped->push_back(user);
        }
      }
    }
    /* Nor the light of geometry lights: dirty the material of the gprim for a change of its
     * light or of its light links (HdCyclesGeometryLight). */
    if (entries[i].primPath.GetNameToken() == GeometryLightChildName() &&
        locators.Intersects(HdLightSchema::GetDefaultLocator()))
    {
      if (!mapped) {
        mapped = entries;
      }
      mapped->emplace_back(entries[i].primPath.GetParentPath(),
                           HdMaterialBindingsSchema::GetDefaultLocator());
    }
    /* Nor material bindings of lights: dirty a light's parameters for a material bound to it as
     * the world or the light's shader (HdCyclesLight::Sync). */
    if (locators.Intersects(HdMaterialBindingsSchema::GetDefaultLocator()) &&
        HdPrimTypeIsLight(_GetInputSceneIndex()->GetPrim(entries[i].primPath).primType))
    {
      if (!mapped) {
        mapped = entries;
      }
      (*mapped)[i].dirtyLocators.insert(HdLightSchema::GetDefaultLocator());
    }
    if (!locators.Intersects(HdPrimvarsSchema::GetDefaultLocator())) {
      continue;
    }
    /* All primvars (added or removed ones): only cameras, which this asks the scene for. */
    const bool allPrimvars = locators.Contains(HdPrimvarsSchema::GetDefaultLocator());
    if (allPrimvars ? _GetInputSceneIndex()->GetPrim(entries[i].primPath).primType !=
                          HdPrimTypeTokens->camera :
                      std::none_of(locators.begin(), locators.end(), IsCameraSettingLocator))
    {
      continue;
    }
    if (!mapped) {
      mapped = entries;
    }
    (*mapped)[i].dirtyLocators.insert(HdCameraSchema::GetDefaultLocator());
  }
  _SendPrimsDirtied(mapped ? *mapped : entries);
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
  std::vector<HdCyclesResyncSceneIndex::MayaPathResync> changed;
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
  HdCyclesResyncSceneIndex::ResyncMayaPaths(changed);
  return int(changed.size());
}

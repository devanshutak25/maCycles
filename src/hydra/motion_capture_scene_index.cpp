/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "hydra/motion_capture_scene_index.h"

#include <algorithm>
#include <iterator>
#include <mutex>
#include <type_traits>
#include <utility>

#include <pxr/base/arch/export.h>
#include <pxr/imaging/hd/overlayContainerDataSource.h>
#include <pxr/imaging/hd/primvarSchema.h>
#include <pxr/imaging/hd/primvarsSchema.h>
#include <pxr/imaging/hd/retainedDataSource.h>
#include <pxr/imaging/hd/sceneIndexPrimView.h>
#include <pxr/imaging/hd/tokens.h>
#include <pxr/imaging/hd/xformSchema.h>

HDCYCLES_NAMESPACE_OPEN_SCOPE

namespace {

/* shortcut: transforms are blended per component, which shrinks fast rotations between the
 * samples; decompose and slerp if more than a few samples per frame are not enough. */
GfMatrix4d Lerp(const GfMatrix4d &a, const GfMatrix4d &b, const double t)
{
  return a * (1.0 - t) + b * t;
}

GfVec3f Lerp(const GfVec3f &a, const GfVec3f &b, const double t)
{
  return a + (b - a) * float(t);
}

template<typename T> VtArray<T> Lerp(const VtArray<T> &a, const VtArray<T> &b, const double t)
{
  if (a.size() != b.size()) {
    return t < 0.5 ? a : b; /* Changing topology: the render delegate leaves out the steps. */
  }
  VtArray<T> result(a.size());
  for (size_t i = 0; i < a.size(); ++i) {
    result[i] = Lerp(a[i], b[i], t);
  }
  return result;
}

VtValue Lerp(const VtValue &a, const VtValue &b, const double t)
{
  return t < 0.5 ? a : b;
}

/* Recorded values at their times, interpolated between them. */
template<typename T> class SampledDataSource final : public HdTypedSampledDataSource<T> {
 public:
  HD_DECLARE_DATASOURCE(SampledDataSource<T>);

  VtValue GetValue(const HdSampledDataSource::Time time) override
  {
    if constexpr (std::is_same_v<T, VtValue>) {
      return GetTypedValue(time);
    }
    else {
      return VtValue(GetTypedValue(time));
    }
  }

  T GetTypedValue(const HdSampledDataSource::Time time) override
  {
    const auto it = std::lower_bound(_times.begin(), _times.end(), time);
    if (it == _times.begin()) {
      return _values.front();
    }
    if (it == _times.end()) {
      return _values.back();
    }
    const size_t i = it - _times.begin();
    if (*it == time) {
      return _values[i];
    }
    return Lerp(_values[i - 1], _values[i], (time - _times[i - 1]) / (_times[i] - _times[i - 1]));
  }

  bool GetContributingSampleTimesForInterval(const HdSampledDataSource::Time start,
                                             const HdSampledDataSource::Time end,
                                             std::vector<HdSampledDataSource::Time> *times) override
  {
    if (times) {
      times->clear();
      for (const float time : _times) {
        if (time >= start && time <= end) {
          times->push_back(time);
        }
      }
    }
    return true;
  }

 private:
  SampledDataSource(std::vector<float> times, std::vector<T> values)
      : _times(std::move(times)), _values(std::move(values))
  {
  }

  std::vector<float> _times;
  std::vector<T> _values;
};

template<typename T>
HdSampledDataSourceHandle MakeSampled(const std::map<float, VtValue> &samples)
{
  std::vector<float> times;
  std::vector<T> values;
  for (const auto &[time, value] : samples) {
    times.push_back(time);
    if constexpr (std::is_same_v<T, VtValue>) {
      values.push_back(value);
    }
    else {
      values.push_back(value.UncheckedGet<T>());
    }
  }
  return SampledDataSource<T>::New(std::move(times), std::move(values));
}

template<typename T> bool AllHolding(const std::map<float, VtValue> &samples)
{
  return std::all_of(samples.begin(), samples.end(), [](const auto &sample) {
    return sample.second.template IsHolding<T>();
  });
}

HdSampledDataSourceHandle MakeSampled(const std::map<float, VtValue> &samples)
{
  if (AllHolding<GfMatrix4d>(samples)) {
    return MakeSampled<GfMatrix4d>(samples);
  }
  if (AllHolding<VtVec3fArray>(samples)) {
    return MakeSampled<VtVec3fArray>(samples);
  }
  if (AllHolding<VtMatrix4dArray>(samples)) {
    return MakeSampled<VtMatrix4dArray>(samples);
  }
  return MakeSampled<VtValue>(samples); /* The nearest sample (instance rotations). */
}

const std::vector<TfToken> &InstancePrimvars()
{
  static const std::vector<TfToken> names = {HdInstancerTokens->instanceTransforms,
                                             HdInstancerTokens->instanceTranslations,
                                             HdInstancerTokens->instanceRotations,
                                             HdInstancerTokens->instanceScales};
  return names;
}

std::mutex g_indicesMutex;
std::vector<HdCyclesMotionCaptureSceneIndex *> g_indices;

}  // namespace

HdCyclesMotionCaptureSceneIndexRefPtr HdCyclesMotionCaptureSceneIndex::New(
    const HdSceneIndexBaseRefPtr &inputSceneIndex)
{
  return TfCreateRefPtr(new HdCyclesMotionCaptureSceneIndex(inputSceneIndex));
}

HdCyclesMotionCaptureSceneIndex::HdCyclesMotionCaptureSceneIndex(
    const HdSceneIndexBaseRefPtr &inputSceneIndex)
    : HdSingleInputFilteringSceneIndexBase(inputSceneIndex)
{
  const std::lock_guard lock(g_indicesMutex);
  g_indices.push_back(this);
}

HdCyclesMotionCaptureSceneIndex::~HdCyclesMotionCaptureSceneIndex()
{
  const std::lock_guard lock(g_indicesMutex);
  g_indices.erase(std::remove(g_indices.begin(), g_indices.end(), this), g_indices.end());
}

HdSceneIndexPrim HdCyclesMotionCaptureSceneIndex::GetPrim(const SdfPath &primPath) const
{
  HdSceneIndexPrim prim = _GetInputSceneIndex()->GetPrim(primPath);
  if (_mode != Mode::Use || !prim.dataSource) {
    return prim;
  }
  const std::shared_lock lock(_mutex);
  const auto it = _overlays.find(primPath);
  if (it != _overlays.end()) {
    prim.dataSource = HdOverlayContainerDataSource::OverlayedContainerDataSources(
        it->second.dataSource, prim.dataSource);
  }
  return prim;
}

SdfPathVector HdCyclesMotionCaptureSceneIndex::GetChildPrimPaths(const SdfPath &primPath) const
{
  return _GetInputSceneIndex()->GetChildPrimPaths(primPath);
}

void HdCyclesMotionCaptureSceneIndex::Begin()
{
  /* A capture that did not end (an error in the host) is dropped. */
  End(false);
  const std::unique_lock lock(_mutex);
  _mode = Mode::Capture;
}

void HdCyclesMotionCaptureSceneIndex::RecordPrim(const SdfPath &path,
                                                 const float time,
                                                 const bool deformation)
{
  const HdSceneIndexPrim prim = _GetInputSceneIndex()->GetPrim(path);
  if (!prim.dataSource) {
    return;
  }
  Record &record = _records[path];
  if (const HdMatrixDataSourceHandle matrixDs =
          HdXformSchema::GetFromParent(prim.dataSource).GetMatrix())
  {
    record[TfToken()][time] = VtValue(matrixDs->GetTypedValue(0.0f));
  }
  const bool geometry = prim.primType == HdPrimTypeTokens->mesh ||
                        prim.primType == HdPrimTypeTokens->basisCurves ||
                        prim.primType == HdPrimTypeTokens->points;
  static const std::vector<TfToken> points = {HdPrimvarsSchemaTokens->points};
  const std::vector<TfToken> &names = prim.primType == HdPrimTypeTokens->instancer ?
                                          InstancePrimvars() :
                                      geometry && deformation ? points :
                                                                std::vector<TfToken>();
  const HdPrimvarsSchema primvars = HdPrimvarsSchema::GetFromParent(prim.dataSource);
  for (const TfToken &name : names) {
    if (const HdSampledDataSourceHandle ds = primvars.GetPrimvar(name).GetPrimvarValue()) {
      /* Arrays are shared, not copied, while the scene keeps the same values. */
      record[name][time] = ds->GetValue(0.0f);
    }
  }
}

int HdCyclesMotionCaptureSceneIndex::Capture(const float time, const bool deformation)
{
  if (_mode != Mode::Capture) {
    return -1;
  }
  const std::unique_lock lock(_mutex);
  /* At the first time every prim, then only the ones dirtied since: the others do not move. */
  const bool first = _times.empty() || time == _times.front();
  if (std::find(_times.begin(), _times.end(), time) == _times.end()) {
    _times.push_back(time);
  }
  if (first) {
    for (const SdfPath &path : HdSceneIndexPrimView(_GetInputSceneIndex())) {
      RecordPrim(path, time, deformation);
    }
  }
  else {
    for (const SdfPath &path : _dirtied) {
      RecordPrim(path, time, deformation);
    }
  }
  return std::exchange(_newDirtied, 0);
}

int HdCyclesMotionCaptureSceneIndex::End(const bool use)
{
  HdSceneIndexObserver::DirtiedPrimEntries dirtied;
  {
    const std::unique_lock lock(_mutex);
    if (_mode == Mode::Off || (use && _mode == Mode::Use)) {
      return int(_overlays.size());
    }
    dirtied = std::move(_held);
    _held.clear();
    /* The plain scene again for the prims that moved. */
    for (const auto &[path, overlay] : _overlays) {
      dirtied.emplace_back(path, overlay.locators);
    }
    _overlays.clear();

    if (use && _mode == Mode::Capture) {
      for (auto &[path, record] : _records) {
        const HdSceneIndexPrim prim = _GetInputSceneIndex()->GetPrim(path);
        const HdPrimvarsSchema primvars = HdPrimvarsSchema::GetFromParent(prim.dataSource);
        std::vector<TfToken> primvarNames;
        std::vector<HdDataSourceBaseHandle> primvarValues;
        HdMatrixDataSourceHandle matrixDs;
        Overlay overlay;
        for (auto &[name, samples] : record) {
          /* Not dirtied yet at a time: the value it had before, at the time captured before. */
          const VtValue *previous = nullptr;
          for (const float time : _times) {
            const auto it = samples.find(time);
            if (it != samples.end()) {
              previous = &it->second;
            }
            else if (previous) {
              samples[time] = *previous;
            }
          }
          if (samples.size() < 2 ||
              std::all_of(samples.begin(), samples.end(), [&](const auto &sample) {
                return sample.second == samples.begin()->second;
              }))
          {
            continue;
          }
          /* Time samples of the input (USD stages) stay. */
          const HdSampledDataSourceHandle inputDs =
              name.IsEmpty() ? HdSampledDataSourceHandle(
                                   HdXformSchema::GetFromParent(prim.dataSource).GetMatrix()) :
                               primvars.GetPrimvar(name).GetPrimvarValue();
          std::vector<HdSampledDataSource::Time> inputTimes;
          if (!inputDs || inputDs->GetContributingSampleTimesForInterval(
                              samples.begin()->first, samples.rbegin()->first, &inputTimes))
          {
            continue;
          }
          const HdSampledDataSourceHandle sampled = MakeSampled(samples);
          if (name.IsEmpty()) {
            matrixDs = HdMatrixDataSource::Cast(sampled);
            overlay.locators.insert(HdXformSchema::GetDefaultLocator());
          }
          else {
            primvarNames.push_back(name);
            primvarValues.push_back(
                HdRetainedContainerDataSource::New(HdPrimvarSchemaTokens->primvarValue, sampled));
            overlay.locators.insert(HdPrimvarsSchema::GetDefaultLocator().Append(name));
          }
        }
        if (overlay.locators.IsEmpty()) {
          continue;
        }
        /* Overlaid on the input's containers: the other xform and primvar fields stay. */
        std::vector<TfToken> names;
        std::vector<HdDataSourceBaseHandle> values;
        if (matrixDs) {
          names.push_back(HdXformSchema::GetSchemaToken());
          values.push_back(HdXformSchema::Builder().SetMatrix(matrixDs).Build());
        }
        if (!primvarNames.empty()) {
          names.push_back(HdPrimvarsSchema::GetSchemaToken());
          values.push_back(HdRetainedContainerDataSource::New(
              primvarNames.size(), primvarNames.data(), primvarValues.data()));
        }
        overlay.dataSource = HdRetainedContainerDataSource::New(
            names.size(), names.data(), values.data());
        dirtied.emplace_back(path, overlay.locators);
        _overlays.emplace(path, std::move(overlay));
      }
    }
    _records.clear();
    _dirtied.clear();
    _times.clear();
    _newDirtied = 0;
    _mode = use ? Mode::Use : Mode::Off;
  }
  /* Outside the lock: the render index asks for the prims again. */
  if (!dirtied.empty()) {
    _SendPrimsDirtied(dirtied);
  }
  const std::shared_lock lock(_mutex);
  return int(_overlays.size());
}

void HdCyclesMotionCaptureSceneIndex::_PrimsAdded(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::AddedPrimEntries &entries)
{
  if (_mode == Mode::Capture) {
    /* mayaHydra 0.8 adds the camera of the frame again when it moves, instead of dirtying it. */
    const std::unique_lock lock(_mutex);
    for (const HdSceneIndexObserver::AddedPrimEntry &entry : entries) {
      _dirtied.insert(entry.primPath);
      ++_newDirtied;
    }
  }
  _SendPrimsAdded(entries);
}

void HdCyclesMotionCaptureSceneIndex::_PrimsRemoved(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::RemovedPrimEntries &entries)
{
  if (_mode != Mode::Off) {
    const std::unique_lock lock(_mutex);
    const auto erase = [&](auto &container, const auto &pathOf) {
      for (auto it = container.begin(); it != container.end();) {
        const bool removed = std::any_of(entries.begin(), entries.end(), [&](const auto &entry) {
          return pathOf(*it).HasPrefix(entry.primPath);
        });
        it = removed ? container.erase(it) : std::next(it);
      }
    };
    const auto key = [](const auto &item) -> const SdfPath & { return item.first; };
    erase(_records, key);
    erase(_overlays, key);
    erase(_dirtied, [](const SdfPath &path) -> const SdfPath & { return path; });
  }
  _SendPrimsRemoved(entries);
}

void HdCyclesMotionCaptureSceneIndex::_PrimsDirtied(
    const HdSceneIndexBase & /*sender*/, const HdSceneIndexObserver::DirtiedPrimEntries &entries)
{
  if (_mode != Mode::Capture) {
    _SendPrimsDirtied(entries);
    return;
  }
  /* Held back until the capture ends: the render delegate keeps the scene of the frame. */
  const std::unique_lock lock(_mutex);
  static const HdDataSourceLocatorSet moving = {HdXformSchema::GetDefaultLocator(),
                                                HdPrimvarsSchema::GetDefaultLocator()};
  for (const HdSceneIndexObserver::DirtiedPrimEntry &entry : entries) {
    if (entry.dirtyLocators.Intersects(moving)) {
      _dirtied.insert(entry.primPath);
      ++_newDirtied;
    }
    _held.push_back(entry);
  }
}

HDCYCLES_NAMESPACE_CLOSE_SCOPE

/* Motion blur for hosts without time samples (see HdCyclesMotionCaptureSceneIndex), for every
 * render index with Cycles. Called from the host's main thread, between draws. */

extern "C" ARCH_EXPORT void HdCyclesMotionBegin()
{
  const std::lock_guard lock(HD_CYCLES_NS::g_indicesMutex);
  for (HD_CYCLES_NS::HdCyclesMotionCaptureSceneIndex *index : HD_CYCLES_NS::g_indices) {
    index->Begin();
  }
}

extern "C" ARCH_EXPORT int HdCyclesMotionCapture(const float time, const int deformation)
{
  const std::lock_guard lock(HD_CYCLES_NS::g_indicesMutex);
  int dirtied = -1;
  for (HD_CYCLES_NS::HdCyclesMotionCaptureSceneIndex *index : HD_CYCLES_NS::g_indices) {
    const int count = index->Capture(time, deformation != 0);
    if (count >= 0) {
      dirtied = std::max(dirtied, 0) + count;
    }
  }
  return dirtied;
}

extern "C" ARCH_EXPORT int HdCyclesMotionEnd(const int use)
{
  const std::lock_guard lock(HD_CYCLES_NS::g_indicesMutex);
  int moving = 0;
  for (HD_CYCLES_NS::HdCyclesMotionCaptureSceneIndex *index : HD_CYCLES_NS::g_indices) {
    moving += index->End(use != 0);
  }
  return moving;
}

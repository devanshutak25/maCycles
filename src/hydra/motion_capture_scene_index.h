/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "hydra/config.h"

#include <pxr/imaging/hd/filteringSceneIndex.h>

#include <atomic>
#include <map>
#include <shared_mutex>
#include <unordered_map>
#include <unordered_set>

HDCYCLES_NAMESPACE_OPEN_SCOPE

TF_DECLARE_WEAK_AND_REF_PTRS(HdCyclesMotionCaptureSceneIndex);

/* Motion blur for hosts whose scene has one time sample per prim (mayaHydra): the host evaluates
 * its scene at the shutter times and draws, this records the transforms, points and instance
 * transforms of the prims at each time, then serves them as time samples, so geometry, instancers
 * and cameras get their motion steps as from a USD stage.
 *
 * Off by default: a pass-through. HdCyclesMotionBegin holds back the dirty notices (the render
 * delegate keeps the scene of the frame, no render restarts), HdCyclesMotionCapture records a
 * time, HdCyclesMotionEnd(1) dirties the moving prims with their samples, HdCyclesMotionEnd(0)
 * goes back to the plain scene. Times are in frames, relative to the frame (the shutter). Prims
 * whose input already has time samples (USD stages) keep them. */
class HdCyclesMotionCaptureSceneIndex final : public HdSingleInputFilteringSceneIndexBase {
 public:
  static HdCyclesMotionCaptureSceneIndexRefPtr New(const HdSceneIndexBaseRefPtr &inputSceneIndex);
  ~HdCyclesMotionCaptureSceneIndex() override;

  HdSceneIndexPrim GetPrim(const SdfPath &primPath) const override;
  SdfPathVector GetChildPrimPaths(const SdfPath &primPath) const override;

  void Begin();
  /* Records the prims at a time; returns the number of prims dirtied since the previous call
   * (the host draws again until none are), -1 outside a capture. */
  int Capture(float time, bool deformation);
  /* Returns the number of moving prims. */
  int End(bool use);

 protected:
  HdCyclesMotionCaptureSceneIndex(const HdSceneIndexBaseRefPtr &inputSceneIndex);

  void _PrimsAdded(const HdSceneIndexBase &sender,
                   const HdSceneIndexObserver::AddedPrimEntries &entries) override;
  void _PrimsRemoved(const HdSceneIndexBase &sender,
                     const HdSceneIndexObserver::RemovedPrimEntries &entries) override;
  void _PrimsDirtied(const HdSceneIndexBase &sender,
                     const HdSceneIndexObserver::DirtiedPrimEntries &entries) override;

 private:
  enum class Mode { Off, Capture, Use };
  /* Values by time; an empty name is the transform. */
  using Samples = std::map<float, VtValue>;
  using Record = std::map<TfToken, Samples>;

  void RecordPrim(const SdfPath &path, float time, bool deformation);

  std::atomic<Mode> _mode = Mode::Off;
  mutable std::shared_mutex _mutex;
  std::unordered_map<SdfPath, Record, SdfPath::Hash> _records;
  /* Use: the data sources of the moving prims, overlaid on their input, and their locators. */
  struct Overlay {
    HdContainerDataSourceHandle dataSource;
    HdDataSourceLocatorSet locators;
  };
  std::unordered_map<SdfPath, Overlay, SdfPath::Hash> _overlays;
  /* Capture: prims dirtied or added since Begin (only they can move), the held back notices, the
   * times in capture order. */
  std::unordered_set<SdfPath, SdfPath::Hash> _dirtied;
  HdSceneIndexObserver::DirtiedPrimEntries _held;
  std::vector<float> _times;
  int _newDirtied = 0;
};

HDCYCLES_NAMESPACE_CLOSE_SCOPE

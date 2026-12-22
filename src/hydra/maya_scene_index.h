/* SPDX-FileCopyrightText: 2026 Devanshu Tak
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

/* What the render delegate knows about mayaHydra's scenes: the layout of their prim paths, and a
 * scene index for what mayaHydra does not give. Only compiled for Maya (WITH_HYDRA_MAYA), other
 * builds have no Maya prims. */

#include "hydra/config.h"

#include <pxr/usd/sdf/path.h>

#include <string>

#ifdef WITH_HYDRA_MAYA
#  include <pxr/imaging/hd/dataSourceLocator.h>
#  include <pxr/imaging/hd/filteringSceneIndex.h>

#  include <vector>
#endif

HDCYCLES_NAMESPACE_OPEN_SCOPE

#ifdef WITH_HYDRA_MAYA

/* The Maya DAG path ("|" as "/") of a mayaHydra prim, "/<delegate>/rprims|sprims/<DAG path>" and
 * for rprims "/<render item>" after it, without the first two elements. Empty for other prims. */
SdfPath MayaHydraDagPath(const SdfPath &primPath);

/* Whether a prim is a mayaHydra rprim at or below a Maya DAG path. Strings: also for the names of
 * Cycles objects, which may not be paths. */
bool IsMayaPrimOf(const std::string &primPath, const std::string &dagPath);

TF_DECLARE_WEAK_AND_REF_PTRS(HdCyclesMayaSceneIndex);

/* Right after HdCyclesResyncSceneIndex, near the end of the Cycles scene index chain.
 *
 * mayaHydra has no way to author light inputs or primvars on its prims: HdCyclesSetPrimOverrides()
 * sets them, GetPrim() overlays them, and a change dirties the prims it reaches. It also completes
 * the notices of mayaHydra 0.8 for edited materials. */
class HdCyclesMayaSceneIndex final : public HdSingleInputFilteringSceneIndexBase {
 public:
  static HdCyclesMayaSceneIndexRefPtr New(const HdSceneIndexBaseRefPtr &inputSceneIndex);
  ~HdCyclesMayaSceneIndex() override;

  HdSceneIndexPrim GetPrim(const SdfPath &primPath) const override;
  SdfPathVector GetChildPrimPaths(const SdfPath &primPath) const override;

  /* A changed prim override: its Maya DAG path (MayaHydraDagPath) and the primvars it changes. */
  struct MayaPathResync {
    SdfPath dagPath;
    HdDataSourceLocatorSet primvars;
  };
  /* Dirties the prims at and below these DAG paths in every Cycles scene index: the light of
   * lights, the given primvars of other prims. */
  static void ResyncMayaPaths(const std::vector<MayaPathResync> &dagPaths);

 protected:
  HdCyclesMayaSceneIndex(const HdSceneIndexBaseRefPtr &inputSceneIndex);

  void _PrimsAdded(const HdSceneIndexBase &sender,
                   const HdSceneIndexObserver::AddedPrimEntries &entries) override;
  void _PrimsRemoved(const HdSceneIndexBase &sender,
                     const HdSceneIndexObserver::RemovedPrimEntries &entries) override;
  void _PrimsDirtied(const HdSceneIndexBase &sender,
                     const HdSceneIndexObserver::DirtiedPrimEntries &entries) override;
};

#else

inline SdfPath MayaHydraDagPath(const SdfPath & /*primPath*/)
{
  return SdfPath();
}

inline bool IsMayaPrimOf(const std::string & /*primPath*/, const std::string & /*dagPath*/)
{
  return false;
}

#endif

HDCYCLES_NAMESPACE_CLOSE_SCOPE

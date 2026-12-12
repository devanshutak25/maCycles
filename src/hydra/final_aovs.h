/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

/* Final-frame AOVs for hosts that bind only the color and depth AOVs (Maya through mayaHydra):
 * the host names the passes it wants (HdCyclesSetFinalAovs), final frames render them besides the
 * Hydra AOV bindings, and the host writes them to OpenEXR files once a frame is done
 * (HdCyclesWriteFinalAovs). */

#pragma once

#include "hydra/config.h"
#include "session/output_driver.h"

#include <pxr/imaging/hd/renderPass.h>

#include <functional>
#include <string>
#include <unordered_map>

CCL_NAMESPACE_BEGIN
class Scene;
CCL_NAMESPACE_END

HDCYCLES_NAMESPACE_OPEN_SCOPE

class HdCyclesSession;

/* The version of the host's final AOV list (changes with every HdCyclesSetFinalAovs call), 0 when
 * it is empty. Render passes sync the AOV bindings again when the version they want differs from
 * the session's finalAovs. */
unsigned int FinalAovsVersion();

/* SyncAovBindings: the Hydra bindings plus bindings without a render buffer for the final AOVs of
 * `version` (none for 0), with "lightgroups" expanded to the light groups of the scene. */
PXR_NS::HdRenderPassAovBindingVector AddFinalAovBindings(
    const PXR_NS::HdRenderPassAovBindingVector &aovBindings,
    CCL_NS::Scene *scene,
    unsigned int version);

/* SyncAovBindings, after it created the passes: the passes of the final AOVs (and the noisy
 * beauty), which the output driver keeps for HdCyclesWriteFinalAovs. */
void FinishFinalAovs(const HdCyclesSession *session,
                     CCL_NS::Scene *scene,
                     unsigned int version,
                     std::unordered_map<PXR_NS::TfToken, std::string, PXR_NS::TfToken::HashFunctor>
                         &passNames);

/* The output driver's final tile write: copy the final AOVs of the session's last sync, after
 * `convert` (the AOV's name, its pixels and channels) but for those holding IDs. */
void StoreFinalAovs(const HdCyclesSession *session,
                    const CCL_NS::OutputDriver::Tile &tile,
                    const std::function<void(const std::string &, float *, size_t)> &convert);

HDCYCLES_NAMESPACE_CLOSE_SCOPE

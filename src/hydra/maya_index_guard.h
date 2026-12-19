/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "hydra/config.h"

#include <pxr/pxr.h>

HDCYCLES_NAMESPACE_OPEN_SCOPE

/* mayaHydra 0.8 (Maya 2027) keeps its Maya node callbacks after the viewport leaves Hydra or a new
 * scene, and asks the deleted render index for its prim types when a dynamic or extension
 * attribute changes: Maya crashes, with any Hydra renderer. Answer for deleted render indices
 * ("not supported", mayaHydra then does nothing), in the import tables of its loaded DLLs. */
void InstallMayaIndexGuard();

HDCYCLES_NAMESPACE_CLOSE_SCOPE

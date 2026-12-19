/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "hydra/maya_index_guard.h"

#if defined(_WIN32) && PXR_VERSION >= 2511

#  include <pxr/imaging/hd/renderIndex.h>

#  include <mutex>
#  include <unordered_set>

#  include <windows.h>

HDCYCLES_NAMESPACE_OPEN_SCOPE

namespace {

std::mutex mutex;
std::unordered_set<const void *> deleted_indices;

using Destructor = void (*)(void *);
using New = HdRenderIndex *(*)(HdRenderDelegate *,
                               const HdDriverVector &,
                               const std::string &,
                               const std::string &);
using IsTypeSupported = bool (*)(const void *, const TfToken &);

Destructor original_destructor = nullptr;
New original_new = nullptr;

void GuardedDestructor(void *index)
{
  original_destructor(index);
  const std::lock_guard<std::mutex> lock(mutex);
  deleted_indices.insert(index);
}

HdRenderIndex *GuardedNew(HdRenderDelegate *delegate,
                          const HdDriverVector &drivers,
                          const std::string &instanceName,
                          const std::string &appName)
{
  HdRenderIndex *const index = original_new(delegate, drivers, instanceName, appName);
  const std::lock_guard<std::mutex> lock(mutex);
  deleted_indices.erase(index);
  return index;
}

/* One for each of rprims, sprims and bprims. */
template<int Kind> struct Guarded {
  static inline IsTypeSupported original = nullptr;

  static bool Call(const void *index, const TfToken &type)
  {
    {
      const std::lock_guard<std::mutex> lock(mutex);
      if (deleted_indices.count(index)) {
        return false;
      }
    }
    return original(index, type);
  }
};

/* Slot of the import address table of a loaded module for a function of usd_hd.dll. */
void **FindImport(const wchar_t *moduleName, const char *symbol)
{
  auto *const base = reinterpret_cast<unsigned char *>(GetModuleHandleW(moduleName));
  if (!base) {
    return nullptr;
  }
  const auto *const nt = reinterpret_cast<const IMAGE_NT_HEADERS *>(
      base + reinterpret_cast<const IMAGE_DOS_HEADER *>(base)->e_lfanew);
  const IMAGE_DATA_DIRECTORY &dir =
      nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
  if (!dir.VirtualAddress) {
    return nullptr;
  }
  for (auto *desc = reinterpret_cast<const IMAGE_IMPORT_DESCRIPTOR *>(base + dir.VirtualAddress);
       desc->Name;
       ++desc)
  {
    if (!desc->OriginalFirstThunk ||
        _stricmp(reinterpret_cast<const char *>(base + desc->Name), "usd_hd.dll") != 0)
    {
      continue;
    }
    auto *names = reinterpret_cast<const IMAGE_THUNK_DATA *>(base + desc->OriginalFirstThunk);
    auto *slots = reinterpret_cast<void **>(base + desc->FirstThunk);
    for (; names->u1.AddressOfData; ++names, ++slots) {
      if (IMAGE_SNAP_BY_ORDINAL(names->u1.Ordinal)) {
        continue;
      }
      const auto *const import = reinterpret_cast<const IMAGE_IMPORT_BY_NAME *>(
          base + names->u1.AddressOfData);
      if (strcmp(import->Name, symbol) == 0) {
        return slots;
      }
    }
  }
  return nullptr;
}

template<typename Function> void Replace(void **slot, Function guarded, Function &original)
{
  DWORD protection;
  if (VirtualProtect(slot, sizeof(void *), PAGE_READWRITE, &protection)) {
    original = reinterpret_cast<Function>(*slot);
    *slot = reinterpret_cast<void *>(guarded);
    VirtualProtect(slot, sizeof(void *), protection, &protection);
  }
}

#  define HD_STRING2(x) #x
#  define HD_STRING(x) HD_STRING2(x)
#  define HD_NS HD_STRING(PXR_INTERNAL_NS)
#  define IS_SUPPORTED(kind) \
    "?Is" kind "primTypeSupported@HdRenderIndex@" HD_NS "@@QEBA_NAEBVTfToken@2@@Z"

}  // namespace

void InstallMayaIndexGuard()
{
  static std::once_flag once;
  std::call_once(once, [] {
    void **const destructor = FindImport(L"hvt.dll", "??1HdRenderIndex@" HD_NS "@@QEAA@XZ");
    void **const create = FindImport(
        L"hvt.dll",
        "?New@HdRenderIndex@" HD_NS "@@SAPEAV12@PEAVHdRenderDelegate@2@AEBV?$vector@PEAVHdDriver@"
        HD_NS "@@V?$allocator@PEAVHdDriver@" HD_NS
        "@@@std@@@std@@AEBV?$basic_string@DU?$char_traits@D@std@@V?$allocator@D@2@@5@2@Z");
    void **const rprim = FindImport(L"mayaHydraLib.dll", IS_SUPPORTED("R"));
    void **const sprim = FindImport(L"mayaHydraLib.dll", IS_SUPPORTED("S"));
    void **const bprim = FindImport(L"mayaHydraLib.dll", IS_SUPPORTED("B"));
    /* All or nothing: another mayaHydra, which may not need this, is left alone. */
    if (!destructor || !create || !rprim || !sprim || !bprim) {
      return;
    }
    Replace(rprim, &Guarded<0>::Call, Guarded<0>::original);
    Replace(sprim, &Guarded<1>::Call, Guarded<1>::original);
    Replace(bprim, &Guarded<2>::Call, Guarded<2>::original);
    Replace(create, &GuardedNew, original_new);
    Replace(destructor, &GuardedDestructor, original_destructor);
  });
}

HDCYCLES_NAMESPACE_CLOSE_SCOPE

#else

HDCYCLES_NAMESPACE_OPEN_SCOPE

void InstallMayaIndexGuard() {}

HDCYCLES_NAMESPACE_CLOSE_SCOPE

#endif

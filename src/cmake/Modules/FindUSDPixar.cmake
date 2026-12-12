# SPDX-License-Identifier: BSD-3-Clause
# Copyright 2019 Blender Foundation.

# Find Hydra, TBB, OpenSubdiv and OpenVDB in a USD installation.
# Variables are matching those output by FindUSDHoudini.cmake.

# MayaUSD's pxrConfig.cmake finds MaterialX, Imath and TBB relative to PXR_USD_LOCATION.
if(NOT PXR_USD_LOCATION)
  set(PXR_USD_LOCATION ${PXR_ROOT})
endif()

find_package(pxr CONFIG REQUIRED PATHS ${PXR_ROOT} NO_DEFAULT_PATH)

if(pxr_FOUND)
  message(STATUS "Found USD: ${PXR_CMAKE_DIR}")
  set(USD_FOUND ON)
  set(_pxr_library_dir ${PXR_CMAKE_DIR}/lib)

  # USD
  set(USD_INCLUDE_DIR ${PXR_INCLUDE_DIRS})
  set(USD_INCLUDE_DIRS ${PXR_INCLUDE_DIRS})
  set(USD_LIBRARIES ar geomUtil hd hdGp hdsi hgi hgiGL sdr usd usdImaging usdGeom usdLux)
  if(TARGET hdMtlx)
    list(APPEND USD_LIBRARIES hdMtlx)
  endif()

  # Python, the one USD was built with (found by pxrConfig.cmake).
  if(TARGET Python3::Python)
    set(PYTHON_INCLUDE_DIR ${Python3_INCLUDE_DIRS})
    set(PYTHON_INCLUDE_DIRS ${Python3_INCLUDE_DIRS})
    set(PYTHON_LIBRARIES ${Python3_LIBRARIES})
    set(USD_OVERRIDE_PYTHON ON)
  endif()

  # OpenSubdiv
  find_library(_opensubdiv_library_cpu_debug_pxr NAMES osdCPU_d osdCPU PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  find_library(_opensubdiv_library_gpu_debug_pxr NAMES osdGPU_d osdGPU PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  find_library(_opensubdiv_library_cpu_release_pxr NAMES osdCPU PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  find_library(_opensubdiv_library_gpu_release_pxr NAMES osdGPU PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  if(_opensubdiv_library_cpu_release_pxr AND _opensubdiv_library_gpu_release_pxr)
    set(OPENSUBDIV_INCLUDE_DIRS ${PXR_INCLUDE_DIRS})
    set(OPENSUBDIV_LIBRARIES
      optimized ${_opensubdiv_library_cpu_release_pxr}
      optimized ${_opensubdiv_library_gpu_release_pxr}
      debug ${_opensubdiv_library_cpu_debug_pxr}
      debug ${_opensubdiv_library_gpu_debug_pxr}
    )
    set(USD_OVERRIDE_OPENSUBDIV ON)
  endif()
  unset(_opensubdiv_library_cpu_debug_pxr CACHE)
  unset(_opensubdiv_library_gpu_debug_pxr CACHE)
  unset(_opensubdiv_library_cpu_release_pxr CACHE)
  unset(_opensubdiv_library_gpu_release_pxr CACHE)

  # OpenVDB
  find_library(_openvdb_library_pxr NAMES openvdb PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  if(_openvdb_library_pxr)
    set(OPENVDB_INCLUDE_DIRS ${PXR_INCLUDE_DIRS})
    set(OPENVDB_LIBRARIES ${_openvdb_library_pxr})
    set(USD_OVERRIDE_OPENVDB ON)
  endif()
  unset(_openvdb_library_pxr CACHE)

  # TBB
  find_library(_tbb_library_debug_pxr NAMES tbb_debug tbb12_debug tbb tbb12 PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  find_library(_tbb_library_release_pxr NAMES tbb tbb12 PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  if(_tbb_library_release_pxr)
    set(TBB_INCLUDE_DIRS ${PXR_INCLUDE_DIRS})
    set(TBB_LIBRARIES
      optimized ${_tbb_library_release_pxr}
      debug ${_tbb_library_debug_pxr}
    )
    set(USD_OVERRIDE_TBB ON)
  endif()
  unset(_tbb_library_debug_pxr CACHE)
  unset(_tbb_library_release_pxr CACHE)

  # OpenColorIO
  if(TARGET OpenColorIO::OpenColorIO)
    set(USD_OVERRIDE_OPENCOLORIO ON)
  else()
    find_library(_opencolorio_library_pxr NAMES OpenColorIO PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
    if(_opencolorio_library_pxr)
      add_library(OpenColorIO::OpenColorIO UNKNOWN IMPORTED)
      set_target_properties(OpenColorIO::OpenColorIO PROPERTIES
        IMPORTED_LOCATION "${_opencolorio_library_pxr}"
        INTERFACE_INCLUDE_DIRECTORIES "${PXR_INCLUDE_DIRS}"
      )
      set(USD_OVERRIDE_OPENCOLORIO ON)
    endif()
  endif()
  unset(_opencolorio_library_pxr CACHE)

  # OpenEXR
  if(TARGET OpenEXR::OpenEXR)
    set(USD_OVERRIDE_OPENEXR ON)
  elseif(EXISTS ${_pxr_library_dir}/cmake/OpenEXR)
    # Versioned library names (OpenEXR-3_3), like MayaUSD: use the CMake package.
    set(OpenEXR_ROOT ${PXR_CMAKE_DIR})
    find_package(OpenEXR CONFIG REQUIRED)
    set(USD_OVERRIDE_OPENEXR ON)
  else()
    find_library(_openexr_library_pxr NAMES OpenEXR OpenCore PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
    if(_openexr_library_pxr)
      add_library(OpenEXR::OpenEXR UNKNOWN IMPORTED)
      set_target_properties(OpenEXR::OpenEXR PROPERTIES
        IMPORTED_LOCATION "${_openexr_library_pxr}"
        INTERFACE_INCLUDE_DIRECTORIES "${PXR_INCLUDE_DIRS}"
      )
      set(USD_OVERRIDE_OPENEXR ON)
    endif()
  endif()
  unset(_openexr_library_pxr CACHE)

  # OpenImageIO
  if(TARGET OpenImageIO::OpenImageIO)
    set(USD_OVERRIDE_OPENIMAGEIO ON)
  elseif(EXISTS ${_pxr_library_dir}/cmake/OpenImageIO)
    # The CMake package, which an OSL built against this OpenImageIO refers to as well.
    set(OpenImageIO_ROOT ${PXR_CMAKE_DIR})
    set(OpenImageIO_DIR ${_pxr_library_dir}/cmake/OpenImageIO)
    set(Imath_DIR ${_pxr_library_dir}/cmake/Imath)
    find_package(OpenImageIO CONFIG REQUIRED)
    set(USD_OVERRIDE_OPENIMAGEIO ON)
  else()
    find_library(_openimageio_library_pxr NAMES OpenImageIO PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
    find_library(_openimageio_util_library_pxr NAMES OpenImageIO_Util PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
    if(_openimageio_library_pxr AND _openimageio_util_library_pxr)
      add_library(OpenImageIO::OpenImageIO UNKNOWN IMPORTED)
      set_target_properties(OpenImageIO::OpenImageIO PROPERTIES
        IMPORTED_LOCATION "${_openimageio_library_pxr}"
        INTERFACE_LINK_LIBRARIES "${_openimageio_util_library_pxr}"
        INTERFACE_INCLUDE_DIRECTORIES "${PXR_INCLUDE_DIRS}"
      )
      set(USD_OVERRIDE_OPENIMAGEIO ON)
    endif()
  endif()
  if(USD_OVERRIDE_OPENIMAGEIO AND MSVC)
    # OpenImageIO 2.5's farmhash.h uses std::bit_cast in C++20 without including <bit>.
    add_compile_options($<$<COMPILE_LANGUAGE:CXX>:/FIbit>)
  endif()
  unset(_openimageio_library_pxr CACHE)

  # MaterialX
  find_library(_materialx_core_library_pxr NAMES MaterialXCore PATHS ${_pxr_library_dir} NO_DEFAULT_PATH)
  # MaterialX targets imported by pxrConfig.cmake may have suffixed names (MaterialXCoreMayaUSD).
  if(_materialx_core_library_pxr OR TARGET MaterialXCore)
    list(APPEND USD_LIBRARIES
      MaterialXCore
      MaterialXFormat
      MaterialXRender
      MaterialXGenGlsl
      MaterialXGenMsl
    )
  endif()
  set(USD_OVERRIDE_MATERIALX ON)

  # The precompiled OSL links another OpenImageIO than the USD package's: only build with one given
  # in OSL_ROOT_DIR, built against that of the USD package.
  if(NOT OSL_ROOT_DIR)
    message(STATUS "OSL is not part of the USD package, disabling WITH_CYCLES_OSL")
    set(WITH_CYCLES_OSL OFF)
  endif()
  if(NOT NANOVDB_ROOT_DIR)
    message(STATUS "NanoVDB is not part of the USD package, disabling WITH_CYCLES_NANOVDB")
    set(WITH_CYCLES_NANOVDB OFF)
  endif()

  unset(_pxr_library_dir)
else()
  message(STATUS "Did not find USD at ${PXR_ROOT}")
endif()

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

#####################################################################
# Maya module: delegate, plug-in and Cycles shader nodes
#####################################################################

# mayaHydra finds the delegate through PXR_PLUGINPATH_NAME, UsdMtlx the shader node definitions
# through PXR_MTLX_PLUGIN_SEARCH_PATHS (maCycles.mod).
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}" "maCycles.mod" ${CMAKE_INSTALL_PREFIX})
# Maya plug-in: Cycles menu, render settings, shader nodes, material and camera sync.
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}/plug-ins" "maCycles.py" "${CMAKE_INSTALL_PREFIX}/plug-ins")
install(DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}/scripts/ DESTINATION scripts
        PATTERN "__pycache__" EXCLUDE)
# Blender's studio HDRIs (CC0, license.txt) for the viewport lighting.
install(DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}/studiolights/ DESTINATION studiolights)
# Render -r cycles (MAYA_RENDER_DESC_PATH in maCycles.mod).
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}" "cyclesRenderer.xml" "${CMAKE_INSTALL_PREFIX}/renderDesc")

# The Cycles Script node compiles OSL shaders with oslc to read their parameters (script.py).
if(WITH_CYCLES_OSL)
  install(PROGRAMS ${OSL_COMPILER} DESTINATION bin)
endif()

# The Cycles shader node registry, like for hcycles' Houdini shader nodes (nodes/ is from
# its houdini folder: shaders.cpp, blender_layout.py, blender_node_layouts.json).
set(LIB
  cycles_session
  cycles_scene
  cycles_device
  cycles_kernel
  cycles_bvh
  cycles_subd
  cycles_integrator
  cycles_graph
  cycles_util
)
if(WITH_CYCLES_OSL)
  list(APPEND LIB cycles_kernel_osl)
endif()
cycles_external_libraries_append(LIB)

add_executable(maya_shaders_node_dump nodes/shaders.cpp ../dome_texture.cpp ../outline.cpp
               ../parallax_occlusion.cpp)
target_include_directories(maya_shaders_node_dump PRIVATE ../..)
target_link_libraries(maya_shaders_node_dump PRIVATE ${LIB})
target_compile_definitions(maya_shaders_node_dump PRIVATE $<$<CXX_COMPILER_ID:MSVC>:NOMINMAX=1>)

# Run it against the USD package's libraries (OpenImageIO, TBB) and the bundled ones.
list(JOIN PLATFORM_BUNDLED_LIBRARY_DIRS ";" _bundled_dirs)
if(WIN32)
  set(_dump_env "PATH=${PXR_ROOT}/bin;${PXR_ROOT}/lib;${_bundled_dirs}")
else()
  set(_dump_env "LD_LIBRARY_PATH=${PXR_ROOT}/lib:$ENV{LD_LIBRARY_PATH}")
endif()
unset(_bundled_dirs)

# shader2maya.py is plain Python, run by Maya's interpreter.
set(_mayapy "${MAYA_LOCATION}/bin/mayapy${CMAKE_EXECUTABLE_SUFFIX}")
set(_nodes_dir ${CMAKE_CURRENT_SOURCE_DIR}/nodes)

add_custom_command(
  OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/shader_nodes.json
  COMMAND ${CMAKE_COMMAND} -E env "${_dump_env}" $<TARGET_FILE:maya_shaders_node_dump>
  DEPENDS maya_shaders_node_dump
  WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
  COMMENT "Dumping Cycles shader nodes"
  VERBATIM
)
add_custom_command(
  OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.json
         ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.mtlx
  COMMAND "${_mayapy}" -I ${CMAKE_CURRENT_SOURCE_DIR}/shader2maya.py
          ${CMAKE_CURRENT_BINARY_DIR}/shader_nodes.json
          ${_nodes_dir}/blender_node_layouts.json
          ${CMAKE_CURRENT_BINARY_DIR}
  DEPENDS ${CMAKE_CURRENT_BINARY_DIR}/shader_nodes.json
          ${CMAKE_CURRENT_SOURCE_DIR}/shader2maya.py
          ${_nodes_dir}/blender_layout.py
          ${_nodes_dir}/blender_node_layouts.json
  COMMENT "Generating the Maya Cycles shader nodes"
  VERBATIM
)
add_custom_target(maya_shader_nodes ALL DEPENDS
  ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.json
  ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.mtlx
)
unset(_dump_env)
unset(_mayapy)
unset(_nodes_dir)

install(FILES ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.json DESTINATION scripts/maCycles)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.mtlx DESTINATION mtlx)

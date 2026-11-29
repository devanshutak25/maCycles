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
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}/scripts/maCycles"
                "__init__.py;materials.py;nodes.py;overrides.py;render.py;settings.py;viewport.py;vp2.py"
                "${CMAKE_INSTALL_PREFIX}/scripts/maCycles")
# Render -r cycles (MAYA_RENDER_DESC_PATH in maCycles.mod).
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}" "cyclesRenderer.xml" "${CMAKE_INSTALL_PREFIX}/renderDesc")
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}/scripts/maCycles" "aovs.py"
                "${CMAKE_INSTALL_PREFIX}/scripts/maCycles")
delayed_install("${CMAKE_CURRENT_SOURCE_DIR}/scripts/maCycles" "bake.py"
                "${CMAKE_INSTALL_PREFIX}/scripts/maCycles")

# The Cycles shader node registry, like for the Houdini shader nodes (houdini/src/shaders.cpp).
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
cycles_external_libraries_append(LIB)

add_executable(maya_shaders_node_dump ../houdini/src/shaders.cpp ../dome_texture.cpp ../parallax_occlusion.cpp)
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
set(_houdini_dir ${CMAKE_CURRENT_SOURCE_DIR}/../houdini)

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
          ${_houdini_dir}/blender_node_layouts.json
          ${CMAKE_CURRENT_BINARY_DIR}
  DEPENDS ${CMAKE_CURRENT_BINARY_DIR}/shader_nodes.json
          ${CMAKE_CURRENT_SOURCE_DIR}/shader2maya.py
          ${_houdini_dir}/src/blender_layout.py
          ${_houdini_dir}/blender_node_layouts.json
  COMMENT "Generating the Maya Cycles shader nodes"
  VERBATIM
)
add_custom_target(maya_shader_nodes ALL DEPENDS
  ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.json
  ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.mtlx
)
unset(_dump_env)
unset(_mayapy)
unset(_houdini_dir)

install(FILES ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.json DESTINATION scripts/maCycles)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/cycles_nodes.mtlx DESTINATION mtlx)

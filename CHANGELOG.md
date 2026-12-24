# Changelog

Notable changes of maCycles, Cycles for Maya. Releases are tagged `maCycles-v<version>`.

## [1.0.0] - TODO(v1) date

The first public release, for Maya 2026 (MayaUSD 0.34.5) and Maya 2027 (MayaUSD 0.38.0) on Windows.

### Features

- Cycles in the Maya viewport through mayaHydra: meshes, curves, lights, cameras and USD stages, with OptiX or the CPU.
  CUDA is built in but untested in Maya.
- Final frames: Render View, image sequences, `Render -r cycles`, AOVs and Cryptomatte in OpenEXR, motion blur.
- Translation of Maya and Arnold materials, and every Cycles shader node as a Maya node, laid out like in Blender.
- Blender-style render settings, outlines, light mixer, studio lights, texture baking, OSL Script node and OpenVDB import.
- OpenImageDenoise and OptiX denoising.

### Changes since the 0.1.0 test builds

- The GPU needs NVIDIA driver 580 or newer. The installer and README said 570, but Cycles then rendered on the CPU.
- The installer keeps Maya 2026 and Maya 2027 apart when you choose the same folder for both.
- Uninstalling an old copy no longer breaks a newer one in another folder.
- The installer works with Windows user names that have letters such as umlauts.
- NVIDIA DLSS is not in the release. The render settings show it only in builds that have it.
- The package has the complete licence texts, including Blosc, LZ4 and the credits for adapted code.
- Displacement shaders displace the mesh. They had no effect in Maya.
- Cycles volume shaders of a shading group render, and no longer change the color of its surface shader.
- TODO(v1) colors follow Maya's rendering space.
- TODO(v1) animated materials and light settings, and image sequences on file nodes, in final renders.
- TODO(v1) errors in one material or on the GPU: reported, no stopped or black renders.
- TODO(v1) roughness of phong shaders with a texture on Cosine Power.
- TODO(v1) changes from hCycles 1.0, with the look changes they bring.

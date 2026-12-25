Cycles for Maya 2026 and 2027
=============================

Blender's [Cycles](https://www.cycles-renderer.org) path tracer as a **Hydra render delegate** in **Maya 2026**
and **Maya 2027**, through mayaHydra, with NVIDIA GPU rendering (OptiX / CUDA), denoising, Cycles shader nodes laid out like Blender,
and Blender-style render settings.

Free and open source, [Apache License 2.0](LICENSE). Not affiliated with or endorsed by the Blender Foundation, Autodesk
or NVIDIA.

## Renders

![The Open Chess Set, rendered with maCycles](src/hydra/maya/images/chess_maCycles.jpg)

*"The Open Chess Set" by Moeen and Mujtaba Sayed / Academy Software Foundation,
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), arrangement, materials and lighting changed. Background:
[Poly Haven](https://polyhaven.com) (CC0). 1024 samples.*

![A living room, rendered with maCycles](src/hydra/maya/images/room_maCycles.jpg)

*Models and environment: [Poly Haven](https://polyhaven.com) (CC0). 16384 samples.*

### The same Maya scene in maCycles and Arnold

![Sinbad in maCycles, left, and in Arnold, right](src/hydra/maya/images/sinbad_side_by_side.jpg)

*"[Sinbad](https://opengameart.org/content/sinbad-the-ogre)" by Zi Ye, Maya version by LFA,
[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/), pose, materials and lighting changed. Environment:
Poly Haven (CC0). This image is CC BY-SA 3.0. It shows the clean references, not the timed renders.*

Render time to the same noise level at 1920x1080, without a denoiser:

| Sinbad | Noise (RMSE) | maCycles | Arnold |
|---|---|---|---|
| GPU, whole frame | 0.0070 | 5.2 s | about 20 s |
| GPU, sampling only | 0.0070 | 3.0 s | about 18 s |
| CPU, whole frame | 0.0156 | 233 s | about 103 s |
| CPU, sampling only | 0.0156 | 228 s | about 102 s |

In this scene maCycles is faster on the GPU and Arnold is faster on the CPU. This is one scene on one PC, not a general
benchmark:

- Every time is a single run. Arnold's times are interpolated between two sample counts. Other programs used some of the
  CPU.
- The two shade skin and cloth differently: in maCycles the skin is 5 to 7 % darker, the straps and belt 20 to 40 %. On
  the 80 % of the pixels that look alike, Arnold needs about 11 s on the GPU instead of 20 s.
- The first maCycles frame takes about 7 s. Maya's start and the first compile of the GPU kernels are not included for
  either renderer.
- The scale of the area lights was corrected by hand for maCycles, because of a bug in the tested build.
- Tested with a pre-release build of maCycles 1.0.0 (Cycles 5.4) and Arnold 7.5.4.0 (MtoA 5.6.4) in Maya 2027.3 on
  Windows 11, GeForce RTX 4090 (driver 621.47), Ryzen 9 5950X.

Arnold, Autodesk and Maya are trademarks or registered trademarks of Autodesk, Inc., and/or its subsidiaries and/or
affiliates. This project is independent and not affiliated with, sponsored by or endorsed by Autodesk.

## Download and install

1. Download the zip for your Maya version from [Releases](https://github.com/devanshutak25/maCycles/releases):
   `maCycles-1.0.0-maya2026-win64.zip` or `maCycles-1.0.0-maya2027-win64.zip`.
2. Close Maya, unzip the whole file and double-click `install.bat`. No administrator rights are needed. It checks Maya,
   MayaUSD and the graphics card and asks for an install folder. The scripts are not signed: if Windows shows "Windows
   protected your PC", click **More info > Run anyway**.
3. Start Maya with the new **Maya 2026 (Cycles)** or **Maya 2027 (Cycles)** shortcut. Maya 2026 needs it: the normal
   icon starts Maya with another USD version, without Cycles.
4. In a viewport choose **Renderer > (Technology Preview) Hydra Cycles**, or **Cycles > Render Viewport with Cycles**.
   The first GPU render can take minutes to start.

To upgrade, run the new `install.bat` and choose the same folder. To uninstall, run `uninstall.bat` in the install
folder (default `%LOCALAPPDATA%\maCycles` or `%LOCALAPPDATA%\maCycles-2027`). The `README.txt` in the zip is the manual.

**Requirements**

- Windows 10 or 11, 64-bit.
- Maya 2026 with MayaUSD 0.34.5, or Maya 2027 with MayaUSD 0.38.0
  ([MayaUSD releases](https://github.com/Autodesk/maya-usd/releases)). The installer warns about other versions, which
  are untested.
- For GPU rendering: NVIDIA RTX 20 series or newer, **driver 580 or newer**. Everything else renders on the CPU.

**Final renders:** set **Render Settings > Render Using** to **Cycles** and use Maya's Render View, **Cycles > Render
Sequence**, or the command line (`-usdVersion 0.25.5` for Maya 2026 only):

```
Render -usdVersion 0.25.5 -r cycles -s 1 -e 10 -rd D:\renders scene.mb
```

**Known limitations** (all of them are in the [artist README](src/hydra/maya/package/README.txt), section 5)

- Tested on one PC with an NVIDIA RTX 4090, with Maya 2026 and 2027. Other cards and PCs without an NVIDIA card are
  untested; CUDA was tested in batch renders only. No AMD or Intel GPU rendering.
- During viewport playback, animated Cycles light and object settings keep their value, and in Maya 2027 animated
  materials too. Final renders are right.
- A displacement texture needs a texture on the surface shader too, else the mesh has no UVs. Glint BSDF needs a texture
  on its Color. A volume shader needs a surface shader in its shading group, or goes on the surface shader itself.
- With Arnold's plug-in loaded, File > New switches a Cycles viewport back to Viewport 2.0.
- The first OptiX render with Open Shading Language prepares GPU code for 10 to 12 minutes.
- `Render scene.mb` without `-r cycles` can end with exit code 0 after a failed render, as with every renderer.
  `Render -r cycles` ends with another code.
- Custom OpenColorIO configurations without an EXR file rule: EXR textures on automatic are read as linear Rec.709.
- The node type ids are in Autodesk's internal range and may change. Then Cycles nodes in `.mb` files become unknown
  nodes; `.ma` files store the names of the types. Save important scenes as `.ma`.
- Render Setup layers: tested with one layer that overrides a color.
- Not translated: aiColorCorrect, aiUserDataColor, aiTriplanar, aiRampRgb, aiNoise, Maya's procedural noises, projection
  and bump3d.
- OpenVDB volumes only through USD, not from aiVolume, Bifrost or Maya fluids.
- The release does not include NVIDIA DLSS.

**Support:** report problems and ask questions in [Issues](https://github.com/devanshutak25/maCycles/issues); section 6
of the artist README says what to add. Changes are in [CHANGELOG.md](CHANGELOG.md).

## Maya 2026 and 2027

> **Status: viewport and final renders.** Cycles renders in the Maya viewport through **mayaHydra** (Hydra for
> Maya, part of MayaUSD): native Maya meshes, materials, lights, cameras and USD stages, on OptiX (default), CUDA or
> CPU. Final frames (Render View, image sequences, `Render -r cycles`) render through the same mayaHydra scene.

| | |
|---|---|
| Maya | 2026, MayaUSD 0.34.5 with **USD 0.25.5** (mayaHydra 0.7.3), Windows 11 |
| | 2027, MayaUSD 0.38.0 with **USD 0.25.11** (mayaHydra 0.8.3): a build of its own, against that USD |
| GPU | NVIDIA RTX 4090, OptiX 8.0 SDK, CUDA 12.8 |
| Not yet | USD 0.24.11 (its OpenImageIO 2.3 is too old) |

**Build** against MayaUSD's USD devkit (`mayausd\USD_0.25.5\devkit.zip` extracted over a copy of that `USD_0.25.5`
folder) with `PXR_ROOT`; the delegate then links MayaUSD's own USD, TBB, OpenImageIO, OpenEXR and MaterialX:

```
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=<install>/usd-0.25.5 ^
  -DPXR_ROOT=<usd-0.25.5 devkit> -DMAYA_LOCATION="C:/Program Files/Autodesk/Maya2026" ^
  -DWITH_CYCLES_HYDRA_RENDER_DELEGATE=ON -DWITH_CYCLES_HYDRA_MAYA_MODULE=ON ^
  -DWITH_CYCLES_DEVICE_OPTIX=ON -DOPTIX_ROOT_DIR=<optix> -DWITH_CYCLES_OSL=OFF -DWITH_CYCLES_OPENVDB=OFF
cmake --build build && cmake --install build
```

For Maya 2027 use its `USD` folder and devkit, `Maya2027` as `MAYA_LOCATION` and `<install>/usd-0.25.11`: one build per
Maya version. NVIDIA DLSS is off unless you build with your own SDK (`-DWITH_CYCLES_DLSS=ON`, see `BUILDING.md`). The
version number is in `src/hydra/maya/maCycles.mod`.

Optional libraries, whose precompiled versions do not work in Maya:

- **OpenVDB**: Maya loads another `openvdb.dll`, so the DLL needs another name: a copy of it, with an import library
  made for that name (`lib /def:`, with a `LIBRARY` line and the exports `dumpbin /exports` lists).
  `-DWITH_CYCLES_OPENVDB=ON -DOPENVDB_ROOT_DIR=<copy> -DWITH_CYCLES_NANOVDB=ON -DNANOVDB_ROOT_DIR=<copy>`
- **OSL** must use MayaUSD's OpenImageIO and Imath: a static build, as `BUILDING.md` describes for Houdini, with the
  CMake packages in `lib/cmake` of the devkit. `-DWITH_CYCLES_OSL=ON -DOSL_ROOT_DIR=<osl>`
- **Path guiding**: a shared OpenPGL built with the devkit's TBB.
  `-DWITH_CYCLES_PATH_GUIDING=ON -Dopenpgl_DIR=<openpgl>/lib/cmake/openpgl-<version>`

**Use:** put a module file in `Documents\maya\modules`:

```
+ MAYAVERSION:2026 PLATFORM:win64 maCycles 1.0.0 <install>/usd-%MULTI_USD_VERSION%
PXR_PLUGINPATH_NAME+:=hydra
PATH+:=.
PXR_MTLX_PLUGIN_SEARCH_PATHS+:=mtlx
MAYA_RENDER_DESC_PATH+=<install>/usd-0.25.5/renderDesc
```

(Maya 2027: `+ MAYAVERSION:2027 PLATFORM:win64 maCycles 1.0.0 <install>/usd-0.25.11`, its `renderDesc`, and one more line
`MAYA_HYDRA_USE_CAMERA_PRIM=0`: the camera prims of mayaHydra 0.8 miss the film fit.) For Maya 2026,
start Maya with `maya.exe -usdVersion 0.25.5` (Maya 2026 starts with USD 0.24.11 by default; then the module finds
no folder and stays off), load the `mayaUsdPlugin`, `mayaHydra` and `maCycles` plug-ins, and choose
**Renderer > (Technology Preview) Hydra Cycles** in the viewport, or **Cycles > Render Viewport with Cycles**.

The `maCycles` plug-in (Python, `plug-ins/` and `scripts/maCycles/` of the module) adds:

- **Cycles > Render Settings** (also the option box of the Renderer menu entry): device, sampling, denoising,
  light paths, film, outlines, overrides and world. The settings are mayaHydra's attributes of
  `defaultRenderGlobals`, saved with the scene; the device is a user preference.
- **Lookdev**: Override Lighting (emissive objects, headlight or a white dome, also in final renders), Viewport
  Lighting (Blender's CC0 studio HDRIs in `studiolights/`, viewport only), clay material, outlines (with their AOVs,
  off per object), and **Cycles > Light Mixer**: a slider per light group that remixes the viewport image.
- **Materials**: Maya shading networks go to Cycles as MaterialX documents (a hidden, unsaved `renderDocument`
  attribute that mayaHydra reads), instead of mayaHydra's UsdPreviewSurface: standardSurface, aiStandardSurface
  and openPBRSurface with all their inputs, lambert, blinn, phong, phongE, anisotropic, surfaceShader, aiFlat,
  layeredShader, aiMixShader, aiLayerShader, aiStandardHair (on curves) and displacement shaders, with file, aiImage,
  place2dTexture, ramp, layeredTexture, checker, bump2d (bump and normal maps), aiNormalMap and the common utility nodes
  (the artist README lists them). Other nodes use their attribute values. A displacement texture needs a texture on the
  surface shader too: mayaHydra gives untextured meshes no UVs.
- **Cycles shader nodes**: every Cycles shader node as a Maya node (`cyclesPrincipledBsdf`, `cyclesNoiseTexture`,
  `cyclesRgbRamp`, `cyclesMixClosure`, ...), with Blender's inputs, labels, menus, panels and defaults, in a
  **Cycles** section of the Hypershade and Node Editor create lists. They connect to each other and to Maya nodes
  both ways; color ramps and curves are Maya ramps. A shading group's Cycles volume and displacement shaders are
  rendered with its Cycles surface shader (a volume shader alone goes on the surface shader). The nodes are generated at
  build time from the Cycles node registry (`maya/shader2maya.py`, like the Houdini shader nodes) with a MaterialX node
  definition per node
  (`mtlx/cycles_nodes.mtlx`, found through `PXR_MTLX_PLUGIN_SEARCH_PATHS`); the render delegate creates the Cycles
  node of each. Maya's own viewport shows them with a simple diffuse
  color; software renders do not show them.
- **Script node** (`cyclesScript`, builds with OSL): an OSL shader file, like Blender's Script node. **Load Shader**
  gives the node an attribute per shader parameter (under Extra Attributes), also after edits of the file; from
  Python `maCycles.script.load(node)`. Needs **Open Shading Language** in the render settings and the CPU or OptiX.
- **OpenVDB volumes** (builds with OpenVDB): USD volumes of a MayaUSD stage. **Cycles > Import OpenVDB Volume** makes
  such a stage of a `.vdb` file or sequence, or of the selected aiVolume shapes, with a Principled Volume.
- **World** without a dome light: color, Cycles sky (multiple scattering) or an environment texture. A USD dome
  light or Arnold's aiSkyDomeLight replaces it.
- **Camera**: the depth of field of the viewport camera (Maya's or Arnold's settings), orthographic cameras.
- **Final renders**: the renderer **Cycles** (Render Settings > Render Using, with a Cycles tab): Maya's Render
  buttons render the current frame into the Render View, **Cycles > Render Current Frame** / **Render Sequence**
  (the frame range of the render settings to image files), Batch Render, and on the command line
  `Render -usdVersion 0.25.5 -r cycles [-s 1 -e 10 -rd <dir> -cam <camera> -samples 256 -denoise 1 -device OPTIX]
  scene.mb` or `mayapy -m maCycles.render scene.mb [-proj <dir> -rd <dir> -s 1 -e 10 -cam <camera>]` (with the
  module's `scripts` folder on `PYTHONPATH` and `MULTI_USD_VERSION=0.25.5`). They use the Final Render samples and
  denoising and the render camera's depth of field; frames go through mayaHydra offscreen (`ogsRender` with its
  Cycles render override), which needs no display. The Render View shows the image while Cycles renders (sample
  count in its caption and the progress bar); Esc stops Cycles. Cycles viewports pause during renders in the GUI.
  Batch renders write the Cycles image themselves (mayabatch's core-profile OpenGL context composites nothing into
  `ogsRender`'s images), with the renderer output transform of Maya's color management (EXR as 32-bit floats);
  `Render` starts one Maya. Render passes (AOVs) go to OpenEXR files with sequences and batch renders; motion blur
  samples the scene over the camera shutter.
- **Baking**: **Cycles > Bake Textures...** bakes a mesh in its UV space to a texture file per pass (combined,
  albedo, normal, AO, emission, roughness; PNG, TIFF, OpenEXR, JPEG, TGA) with a UV set, UDIM tiles, margin,
  normal space and Selected to Active with a cage, like Blender. In scripts, also in `mayapy` and batch:
  `maCycles.bake.bake('ball', passes=('albedo', 'normal'), path='D:/tex/ball_<Pass>.png', size=2048, samples=64)`.
- Textured display for Cycles viewports, which mayaHydra needs to get the UVs of meshes, and one restart of the
  viewport render a few seconds after it starts in scenes with file textures (Maya adds the UVs once it has loaded
  them, which mayaHydra misses).

**Package for artists:** `src/hydra/maya/package` has a per-user installer for both Maya versions (`install.bat` /
`install.ps1`, Windows PowerShell 5.1, no admin rights: checks Maya, MayaUSD and the GPU, copies the install, writes the
module file and the shortcuts; `uninstall.bat` restores) and the artist `README.txt`, a template for both versions. Zip
them next to the `usd-0.25.5` or `usd-0.25.11` install folder: one Maya version per zip.

Maya-specific changes: CMake support for USD packages like MayaUSD's devkit (versioned and suffixed library names,
its Python), no bundled DLLs whose names clash with Maya's or Arnold's (`sycl8.dll`, `vulkan-1.dll`), a fix for a
crash with indexed basis curves (mayaHydra's light and camera gizmos), a crash with empty normals, viewport-only
geometry (wireframe selection highlights, unlit gizmos) left out of the render, `cycles:world:` and
`cycles:camera:` render settings, fixes of the MaterialX translation (bump, object space normal maps), and native
Cycles nodes in MaterialX documents (also mixed with MaterialX nodes).

## Base: Cycles for hCycles

maCycles is built on the Cycles fork of [hCycles](https://github.com/devanshutak25/hcycles), the Cycles renderer for
SideFX Houdini, which started from Christopher Hosken's [hdCycles](https://projects.blender.org/cjhosken/hdCycles). It carries two patch series on top of Blender's Cycles `main`:

- `hc/core`: Cycles core and kernel changes.
- `hc/hydra`: Hydra render delegate changes, on top of `hc/core`.

For Houdini, use hCycles instead of this repository.

Cycles Renderer
===============

Cycles is a path tracing renderer focused on interactivity and ease of use, while supporting many production features.

https://www.cycles-renderer.org

## Building

Cycles can be built as a standalone application or a Hydra render delegate. See [BUILDING.md](BUILDING.md) for instructions.

## Examples

The repository contains example xml scenes which could be used for testing.

Example usage:

    ./cycles scene_monkey.xml

You can also use optional parameters (see `./cycles --help`), like:

    ./cycles --samples 100 --output ./image.png scene_monkey.xml

For the OSL scene you need to enable the OSL shading system:

    ./cycles --shadingsys osl scene_osl_stripes.xml

## Contact

For help building or running Cycles, see the channels listed here:

https://www.cycles-renderer.org/development/

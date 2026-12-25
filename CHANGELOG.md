# Changelog

Notable changes of maCycles, Cycles for Maya. Releases are tagged `maCycles-v<version>`.

## [1.0.0] - 2026-12-25

The first public release, for Maya 2026 (MayaUSD 0.34.5) and Maya 2027 (MayaUSD 0.38.0) on Windows.

### Features

- Cycles in the Maya viewport through mayaHydra: meshes, curves, lights, cameras and USD stages, with OptiX or the CPU.
  CUDA works in batch renders; it is untested in the viewport.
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

#### New look: old renders do not match

- Cycles renders in Maya's rendering space, ACEScg by default. Colored materials and textures are less saturated, as in
  Maya's own renderers; greys, lights and world colors keep their values. EXR and pass files hold ACEScg values: they
  were linear Rec.709, so change compositions that expect that. Scenes in linear Rec.709 do not change.
- Light linking: lights are no longer counted twice, so scenes that use it get darker.
- Bump and normal maps have their full strength at scales below 1.
- Coats of layered materials and OpenPBR materials changed.
- Light Radius and Light Angle only soften shadows. They changed the brightness of point, spot and directional lights too.
- Textures in USD stages marked sRGB are decoded, so they get darker.

#### Fixed

- Displacement shaders displace the mesh. They had no effect in Maya.
- Cycles volume shaders of a shading group render, and no longer change the color of its surface shader.
- Animated materials, animated Cycles settings of lights and objects, and image sequences on file nodes change from frame
  to frame in final renders. They stayed at the first frame.
- One material that cannot be translated no longer stops a render: a warning names it.
- A render that fails on the GPU stops with an error, and `Render -r cycles` with an exit code other than 0. It wrote a
  black image and reported success. A color configuration that cannot be loaded is an error too.
- Phong shaders with a texture on Cosine Power have the right roughness.
- Undo and scripts that change a Cycles render setting change the render too.
- Render settings of one scene no longer come back in new scenes of later Maya sessions.
- Opening a scene no longer marks it as changed.
- The Render View shows the image when Arnold is the current renderer.
- `Render -r cycles` works in Maya 2026 with an installed package. It said "Cannot open renderer description file".
- Point and spot lights use their Light Radius in Maya 2027. Spot lights were always soft and too dark, point lights
  always hard.
- Scaled area lights have the right size and brightness: Maya's in Maya 2027 and Arnold's in both versions. Their scale
  counted twice. Arnold area lights cast shadows in Maya 2027.
- Arnold sky dome lights use the color space set on their texture.
- Without a device saved in the render settings, the environment variable `CYCLES_DEVICE` applies in the Maya window.
- Final frames rendered in the Maya 2027 window no longer show the highlight of selected objects.
- A final frame could return before it was rendered: a black bake, or the image of the frame before.
- The fixes of hCycles 1.0, on which this version is based, and its new Glint BSDF node.

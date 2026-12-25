Cycles for Maya @MAYA@ (maCycles)
===============================

Blender's Cycles path tracer inside Maya @MAYA@. Cycles renders in the Maya viewport (through mayaHydra,
which comes with MayaUSD): your Maya meshes, materials, lights and cameras, and USD stages. It adds a
Cycles menu with render settings, translates Maya materials, and has Blender's Cycles shader nodes.

Downloads, changelog and problem reports: https://github.com/devanshutak25/maCycles


1. Requirements
---------------

- Windows 10 or 11, 64-bit.
- Autodesk Maya @MAYA@ with MayaUSD @MAYAUSD@. The installer warns you if your MayaUSD version is
  different. Other versions are untested: Cycles may not load, or Maya may crash. If that happens,
  install MayaUSD @MAYAUSD@ (https://github.com/Autodesk/maya-usd/releases).
- Graphics card:
  - Recommended: NVIDIA RTX (20 series or newer) with NVIDIA driver 580 or newer. Cycles renders on
    the GPU with OptiX. An older driver is not used: Cycles then renders on the CPU.
  - Anything else (older NVIDIA cards, AMD, Intel): Cycles renders on the CPU, which is slower.
- About 400 MB of disk space. No administrator rights are needed.


2. Install
----------

1. Close Maya.
2. Unzip the whole zip file to any folder (for example your Downloads folder). Right-click the zip >
   Extract All. Do not run the installer from inside the zip window.
3. Double-click install.bat in the unzipped folder.
   - If Windows shows "Windows protected your PC", click "More info" > "Run anyway".
   - The installer checks Maya, MayaUSD and your graphics card and tells you what it found.
   - It asks for an install folder. Press Enter to use the default
     (C:\Users\<you>\AppData\Local\@DIR@), or type another folder (use a new or empty folder whose
     path has only plain English letters, for example D:\@DIR@). If your user name has other
     letters, the default is C:\@DIR@.
4. When it says "maCycles is installed", press a key to close the window. You can delete the
   unzipped folder and the zip now.

The installer adds:
- a "Maya @MAYA@ (Cycles)" shortcut on your desktop and in the Start menu,
- the file @MOD@ in your Maya modules folder (Documents\maya\modules), which tells Maya where
  Cycles is. If you already had a @MOD@ or a "Maya @MAYA@ (Cycles)" shortcut, the old one is kept
  as <name>.maCycles-backup and put back when you uninstall.
It does not change your Maya preferences.

Installing a newer version (also over 0.1.0): run its install.bat and choose the same folder. It
replaces the old one. If you choose another folder, the shortcuts use the new one; you can then run
uninstall.bat in the old folder. Both leave your scenes alone.

Cycles for Maya 2026 and for Maya 2027 are separate downloads and can be installed side by side. Each
has its own folder: if you choose the folder of the other one, the installer adds the Maya version to
the folder name.


3. First render
---------------

1. Start Maya with the "Maya @MAYA@ (Cycles)" shortcut.
[2026]
   Important: the normal Maya 2026 icon does not have Cycles. Cycles needs Maya to start with
   MayaUSD's USD 0.25.5, which only the Cycles shortcut does. Your normal Maya is not changed.
[/2026]
[2027]
   With the normal Maya 2027 icon, load maCycles first: Windows > Settings/Preferences > Plug-in Manager.
[/2027]
2. Make or open a scene with some objects and a light (with no light, Cycles uses a grey world light).
3. In the viewport's panel menu choose Renderer > (Technology Preview) Hydra Cycles.
   Or use the new Cycles menu in Maya's main menu bar > Render Viewport with Cycles.
   The first GPU render after installing (or after a driver update) can take a minute to start while
   the GPU code is prepared. The viewport keeps refining the image (noise goes away over time).
4. To go back to Maya's own viewport: Renderer > Viewport 2.0.

Cycles menu (main menu bar):
- Render Settings... : Blender-style panels: Device (Automatic / OptiX / CUDA / CPU, GPU devices,
  Use CPU Too), Sampling (samples, noise threshold, viewport sampling, denoising,
  sampling pattern, animated seed), Light Paths, Lights, Film (exposure, transparent
  background, pixel filter, mist), Outlines, Volumes, Simplify (texture/volume resolution, culling),
  Subdivision, Curves, Camera (disable depth of field, bokeh, panoramas), Override (see "Lookdev"),
  Performance (pixel size, tile size, BVH) and the World (color, sky or environment texture) used
  when the scene has no dome light.
  The settings are saved with the scene; the device is your own preference. Until you choose one, the
  environment variable CYCLES_DEVICE (OPTIX, CUDA or CPU) applies when it is set. The option box next to
  Renderer > Hydra Cycles opens the same window. Some settings restart the viewport render.
- Render Viewport with Cycles, Restart Viewport Render.
- Light Mixer... : a slider per light group (see "Lookdev").
- Render Current Frame, Render Sequence (final frames, see section 4).
- Bake Textures...: bakes the selected mesh in its UV space to a texture file per pass (combined,
  albedo, normal, ambient occlusion, emission, roughness). Select the mesh and choose Use Selection;
  with more meshes selected the last one is baked and the others are the sources of Selected to
  Active (high to low poly, with an optional cage). The mesh must be visible. It stays in the
  scene during Selected to Active bakes and shadows its sources in Combined and AO.
- Translate Maya Materials (on by default), Update Materials.

Lookdev (Cycles > Render Settings):
- Override > Material Override: Clay renders every surface grey.
- Override > Override Lighting: ignore the lights and the world. Emissive Objects (only glowing
  objects light the scene), Headlight (a light along the camera) or Dome Light (a white world).
  Final renders use it too: set it back to Off when you are done.
- Override > Viewport Lighting: the same for the Cycles viewport only. Studio Light lights the scene
  with one of Blender's eight studio HDRIs (or your own image): choose it, its strength and rotation
  there. Final renders keep the lights of the scene.
- Outlines: lines along silhouettes and creases. The first render with them can take minutes to start
  on the GPU while more GPU code is prepared. An object's Attribute Editor > Cycles > Outlines turns
  them off for it.
- Cycles > Light Mixer: give your lights a Light Group (Attribute Editor > Cycles > Light Group),
  turn Light Mix on, and balance the groups with the sliders while the viewport renders. Viewport
  only: copy the weights you like to the lights' intensity for final renders.
- Light Paths > Fake Caustics: On gives glass and water tinted see-through shadows without noise.

Materials:
- Displacement: the Attribute Editor of a displacement shader has Cycles > Displacement Method (Both:
  displaced surface plus bump for fine detail, Bump only, or Displacement only). The mesh needs
  enough faces. Maya gives Cycles the UVs of a mesh only when its surface shader has a texture: with
  a displacement texture alone, connect the texture also to an input that does not change the look,
  like Ambient Color of a lambert or Coat Color of a standardSurface without coat. Otherwise the
  whole mesh gets the displacement of one point of the texture.
- Maya materials are translated for Cycles: standardSurface, openPBRSurface, aiStandardSurface,
  lambert, blinn, phong, phongE, anisotropic, surfaceShader, aiFlat, layeredShader, aiMixShader,
  aiLayerShader, aiStandardHair (on curves), displacement shaders, with file textures (color
  spaces, UDIMs) and aiImage, place2dTexture, ramp, layeredTexture, checker, bump2d / aiBump2d
  (bump and normal maps), aiNormalMap, and the common utility nodes (blendColors, reverse, clamp,
  condition, setRange, remapValue/Color/Hsv, multiplyDivide, plusMinusAverage, luminance,
  gammaCorrect, contrast, colorCorrect, rgbToHsv/hsvToRgb, vectorProduct, samplerInfo, floatMath,
  colorMath, aiAdd/Subtract/Multiply/Divide, aiRange, aiFacingRatio). Other nodes render with their
  attribute values only. Colors follow Maya's color management (rendering space and texture color
  spaces).
- Cycles shader nodes: in the Hypershade (or Node Editor) Create list, open the "Cycles" section.
  It has every Cycles node with Blender's names and settings (Principled BSDF, Noise Texture, Color
  Ramp, Mix Shader, ...). Connect them like any Maya node, also to and from Maya nodes. Assign a
  Cycles surface shader to objects like any Maya material. A shading group's Cycles volume and
  displacement shaders are used too: the volume needs a Cycles surface shader in the group, like
  Transparent BSDF. For a volume alone, connect the volume shader as the surface shader.
  Glint BSDF needs a texture on its Color, or the mesh has no UVs and it looks like a mirror.

- Script node (OSL): create Cycles > Script, choose an .osl or .oso file in Shader File and press Load
  Shader: the shader's inputs appear under Extra Attributes. Press it again after editing the file.
  Turn on Cycles > Render Settings > Device > Open Shading Language, or the node renders black.
  The first OptiX render with it can take 10 minutes or more to start while the GPU code is prepared.

Volumes: Cycles > Import OpenVDB Volume... loads a .vdb file or a numbered sequence as a USD stage with a
Principled Volume shader (select an aiVolume first to take its file). To change the look, select
"principled_volume" under the stage in the Outliner and edit its inputs in the Attribute Editor.

Cameras: depth of field of the viewport camera (Maya's or Arnold's camera settings) and
orthographic cameras work. Arnold's aiSkyDomeLight works as a dome light.
Lights: Maya point, spot (cone angle), directional, area and Arnold area lights. Spot
penumbra and dropoff, shadow color and emit diffuse/specular are used. Light falls off with the
square of the distance as in Arnold, whatever the Decay Rate says, unless "Use Maya Decay Rate" is on
in the Cycles section of the light's Attribute Editor.


4. Final-frame and batch rendering
----------------------------------

In Maya: Windows > Rendering Editors > Render Settings > "Render Using": Cycles. The Cycles tab has
the final Samples (default 256) and Denoise (default on); the other settings come from
Cycles > Render Settings. Final frames look like the Cycles viewport (same materials, lights,
world and depth of field), with the final samples.

- Render > Render Current Frame (or Cycles > Render Current Frame): renders the frame of the
  render camera into the Render View, which shows the image while Cycles renders (the sample count
  is in the progress bar and under the image). Esc stops the render.
- Cycles > Render Sequence: renders Maya's frame range (Render Settings > Common: frame range,
  renderable cameras, file name prefix, image format) into the project's images folder.
- Batch / command line, without opening Maya (use Maya's Render.exe, in Maya's bin folder@FLAGNOTE@):

    Render @USDARGS@-r cycles -s 1 -e 10 -rd D:\renders scene.mb

  Options: -s / -e start and end frame, -rd image folder, -cam camera, -samples N, -denoise 0|1,
  -device OPTIX|CUDA|CPU. Batch renders start Maya once before the first frame. Images follow
  Render Settings > Color Management ("Apply Output Transform to Renderer"); EXR files are
  32-bit float, in the rendering space (ACEScg by default) without that transform.

Render passes: the AOVs frame of the Cycles tab writes light, data, Outline and Cryptomatte passes to
OpenEXR with Render Sequence and batch renders. Motion blur: the Motion Blur frame of the same tab.

Render farms: a failed render (e.g. out of GPU memory) stops "Render -r cycles" with an exit code other
than 0 and writes no image for that frame. Render without -r cycles can end with exit code 0, as with every
renderer: set the environment variable MAYA_BATCH_RENDERING_STOPS_ON_ERROR=1 to change that.

Render Setup layers render, in the Render View and with "Render -r cycles". Tested with one layer that
overrides a color; larger setups are untested. Not yet: OptiX temporal denoising of sequences.

During a render in Maya, Cycles viewports pause and then start again, and Maya waits for the render (like Maya Software): Esc
stops it; the Render View's stop button is for IPR only.


5. Known limitations
--------------------

- Tested on one PC only (Windows 11, NVIDIA RTX 4090) with Maya 2026 and Maya 2027. Other graphics cards and PCs
  without an NVIDIA card are untested, and CUDA was tested in batch renders only. AMD and Intel graphics cards
  are not used.
- While a Cycles viewport plays an animation, animated Cycles settings of lights and objects keep their value.
[2027]
  Animated materials keep the look of the first frame during playback too, because Maya sends no change then.
  They are right again when playback stops and when you scrub.
[/2027]
  Final renders are right.
- Displacement: a texture on the displacement shader alone moves the whole mesh by one value, because Maya gives
  Cycles no UVs when the surface shader has no texture. Section 3, Materials, has a workaround.
- A volume shader in a shading group without a surface shader shows as a grey surface. Connect it as the surface
  shader.
- Glint BSDF needs a texture on its Color.
- Textures on lights: only a file node on the Color of Arnold's sky dome light. Other lights with a texture on
  Color give no light.
- With Arnold's plug-in loaded, File > New switches a Cycles viewport back to Viewport 2.0, sometimes a moment
  later. Choose Cycles > Render Viewport with Cycles again.
- Custom OpenColorIO configurations without a file rule for EXR: EXR textures on automatic color space are read
  as linear Rec.709. Maya's own configurations are not affected.
- Animated numbers in aiImage file names and movie files as textures are untested.
- In an open Cycles render settings window, menus show an undone value only after you open the window again.
- After an update from 0.1.0, the first new scene can still start with render settings that the old version kept.
- Panorama, Override Lighting and Material Override also change final frames.
- Final frames rendered in the Maya window use the tile size, BVH, Simplify and "Use CPU Too" that the viewport
  started with. Batch renders use the current ones.
- Render passes of in-between frames (1.5, ...) are saved with the whole frame number and overwrite each other.
- Images other than EXR are 8-bit, and dark unless "Apply Output Transform to Renderer" is on in Render
  Settings > Color Management (Maya's default is off).
[2026]
- Only through the "Maya @MAYA@ (Cycles)" shortcut (USD 0.25.5); not with Maya's default USD 0.24.11.
[/2026]
[2027]
- mayaHydra 0.8 crashes when a viewport leaves a Hydra renderer. Cycles works around it in memory while it is
  loaded; a MayaUSD other than 0.38.0 may still crash.
- Cycles turns off mayaHydra's camera prims (MAYA_HYDRA_USE_CAMERA_PRIM=0) for every Hydra renderer.
[/2027]
- The first OptiX render with a feature can freeze Maya for minutes while GPU code is prepared. The first one with
  Open Shading Language took 10 to 12 minutes here, and as long again for a scene that also has OpenVDB volumes.
  Later renders with the same driver start at once. The CPU has no such wait.
- Final frames: see section 4 for what is not supported yet, and for the exit code of "Render scene.mb" without
  -r cycles.
- In scenes with file textures, a Cycles viewport restarts once about 3 seconds after it starts (this
  makes sure the textures get their UVs). This is expected. If a texture that loads slowly still has
  no UVs, choose Cycles > Restart Viewport Render.
- Not translated yet: aiColorCorrect, aiUserDataColor, aiTriplanar, aiRampRgb, aiNoise, Maya's
  procedural noises, projection, bump3d; ramp noise and Four Corner ramps;
  Coverage, Mirror, Stagger and Translate Frame of place2dTexture; UDIM file names of ZBrush and Mudbox.
- OpenVDB volumes only through USD (Cycles > Import OpenVDB Volume, or your own USD stages): not from
  aiVolume, Bifrost or Maya fluids directly. Maya's own viewport does not draw them. Very wide volumes can
  show cuts and speckles: turn on Volumes > Biased.
- The Script node (OSL) works on the CPU and OptiX, not CUDA. Load Shader cannot be undone.
- Cycles shader nodes show a simple diffuse color in Maya's own viewport (Viewport 2.0) and render
  that way in other renderers.
- USD cameras inside a USD stage have no depth of field in the viewport.
[2026]
- Selection highlights, wireframes and manipulators are not drawn in Cycles viewports.
[/2026]
- A scene saved with Cycles shader nodes opens in a Maya without Cycles with "unknown node" warnings;
  Maya keeps the nodes, and they work again in the Cycles shortcut. Cycles settings of lights and
  objects can be lost if you save the scene there.
- The Cycles shader nodes do not have node ids registered at Autodesk: the ids are in the range Autodesk keeps for
  internal use. Another plug-in could use the same ones, and a later version of maCycles may change them. Maya
  Binary files (.mb) store the ids, so the Cycles nodes in them can then become unknown nodes. Save important scenes
  as Maya ASCII (.ma), which stores the names of the node types.
- GPU memory: other programs using the GPU (games, other 3D apps, browsers) leave less for Cycles.
  If the viewport stays black on a big scene, close them or switch the device to CPU in Render Settings.


6. Reporting a problem
----------------------

Open an issue at https://github.com/devanshutak25/maCycles/issues. Issues are public: do not attach
anything confidential. Please add:
- What you did and what happened (a screenshot or screen recording helps a lot).
- The scene, if you can share it (or a small scene that shows the problem).
- The file BUILD_INFO.txt from the install folder (it says which build you have).
- The Maya log: maya_output.txt in the install folder
  (default C:\Users\<you>\AppData\Local\@DIR@\maya_output.txt). The Cycles shortcut writes
  everything from Maya's output window into it. It is rewritten every time Maya starts, so copy it
  before you start Maya again.
- Errors in the Script Editor (Windows > General Editors > Script Editor): copy the text of the
  top half.
- After a crash: the newest *.crash and MayaCrashLog*.log files in your temp folder (type %TEMP% in
  the Explorer address bar).
- Your GPU and driver (the installer window shows them; run install.bat again to see them, then
  close the window when it asks for the folder).


7. Uninstall
------------

1. Close Maya.
2. Double-click uninstall.bat in the install folder
   (default C:\Users\<you>\AppData\Local\@DIR@; type %LOCALAPPDATA%\@DIR@ in the Explorer
   address bar).
It removes the shortcuts and the Maya module file (or puts back what was there before) and deletes
the install folder. Scenes you made keep their Cycles settings and nodes.


8. License
----------

maCycles and Cycles are free software under the Apache License 2.0. Source code:
https://github.com/devanshutak25/maCycles. The third-party components and their licenses are
listed in THIRD_PARTY_NOTICES.txt; the license texts are in the "licenses" folder and in
usd-@USD@\license. Not affiliated with or endorsed by the Blender Foundation, Autodesk or NVIDIA.
Maya and MayaUSD are not included and are licensed by Autodesk.

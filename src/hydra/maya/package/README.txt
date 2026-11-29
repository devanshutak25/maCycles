Cycles for Maya 2026 (maCycles) - test build
============================================

Blender's Cycles path tracer inside Maya 2026. Cycles renders in the Maya viewport (through mayaHydra,
which comes with MayaUSD): your Maya meshes, materials, lights and cameras, and USD stages. It adds a
Cycles menu with render settings, translates Maya materials, and has Blender's Cycles shader nodes.

This is a test build. Please report problems (see "Reporting a problem" below).


1. Requirements
---------------

- Windows 10 or 11, 64-bit.
- Autodesk Maya 2026 with MayaUSD 0.34.5. The installer warns you if your MayaUSD version is
  different. Other versions are untested: Cycles may not load, or Maya may crash. If that happens,
  install MayaUSD 0.34.5.
- Graphics card:
  - Recommended: NVIDIA RTX (20 series or newer) with NVIDIA driver 570 or newer. Cycles renders on
    the GPU with OptiX.
  - Anything else (older NVIDIA cards, AMD, Intel, or no driver update): Cycles renders on the CPU.
    Everything works, it is just slower.
- About 160 MB of disk space. No administrator rights are needed.


2. Install
----------

1. Close Maya.
2. Unzip the whole zip file to any folder (for example your Downloads folder). Right-click the zip >
   Extract All. Do not run the installer from inside the zip window.
3. Double-click install.bat in the unzipped folder.
   - If Windows shows "Windows protected your PC", click "More info" > "Run anyway".
   - The installer checks Maya, MayaUSD and your graphics card and tells you what it found.
   - It asks for an install folder. Press Enter to use the default
     (C:\Users\<you>\AppData\Local\maCycles), or type another folder (use a new or empty folder whose
     path has only plain English letters, for example D:\maCycles).
4. When it says "maCycles is installed", press a key to close the window. You can delete the
   unzipped folder and the zip now.

The installer adds:
- a "Maya 2026 (Cycles)" shortcut on your desktop and in the Start menu,
- the file maCycles.mod in your Maya modules folder (Documents\maya\modules), which tells Maya where
  Cycles is. If you already had a maCycles.mod or a "Maya 2026 (Cycles)" shortcut, the old one is kept
  as <name>.maCycles-backup and put back when you uninstall.
It does not change your Maya preferences.

Installing a newer build: run its install.bat and choose the same folder. It replaces the old one.


3. First render
---------------

1. Start Maya with the "Maya 2026 (Cycles)" shortcut.
   Important: the normal Maya 2026 icon does not have Cycles. Cycles needs Maya to start with
   MayaUSD's USD 0.25.5, which only the Cycles shortcut does. Your normal Maya is not changed.
2. Make or open a scene with some objects and a light (with no light, Cycles uses a grey world light).
3. In the viewport's panel menu choose Renderer > (Technology Preview) Hydra Cycles.
   Or use the new Cycles menu in Maya's main menu bar > Render Viewport with Cycles.
   The first GPU render after installing (or after a driver update) can take a minute to start while
   the GPU code is prepared. The viewport keeps refining the image (noise goes away over time).
4. To go back to Maya's own viewport: Renderer > Viewport 2.0.

Cycles menu (main menu bar):
- Render Settings... : device (Automatic / OptiX / CUDA / CPU), samples, time limit, noise threshold,
  denoising, light bounces, clamping, caustics, exposure, transparent background, and the World
  (color, sky or environment texture) used when the scene has no dome light. The settings are saved
  with the scene; the device is your own preference. The option box next to Renderer > Hydra Cycles
  opens the same window.
- Render Viewport with Cycles, Restart Viewport Render.
- Translate Maya Materials (on by default), Update Materials.

Materials:
- Maya materials are translated for Cycles: standardSurface, openPBRSurface, aiStandardSurface,
  lambert, blinn, phong, phongE, anisotropic, surfaceShader, aiFlat, aiMixShader, with file and
  aiImage textures, place2dTexture, bump2d (bump and normal maps), aiNormalMap, checker, blendColors,
  reverse, multiplyDivide and luminance nodes. Other nodes render with their attribute values only.
- Cycles shader nodes: in the Hypershade (or Node Editor) Create list, open the "Cycles" section.
  It has every Cycles node with Blender's names and settings (Principled BSDF, Noise Texture, Color
  Ramp, Mix Shader, ...). Connect them like any Maya node, also to and from Maya nodes. Assign a
  Cycles surface shader to objects like any Maya material. A shading group's Cycles volume and
  displacement shaders are used too.

Cameras: depth of field of the viewport camera (Maya's or Arnold's camera settings) and
orthographic cameras work. Arnold's aiSkyDomeLight works as a dome light.


4. Final-frame and batch rendering
----------------------------------

[PLACEHOLDER - to be written when final-frame rendering is in the build.]
[How to render a frame or a sequence to image files with Cycles (Render View / batch / command line),
 output formats and AOVs, and its limitations.]

In this build Cycles renders in the viewport only: Render > Render Current Frame, Render Sequence and
batch rendering use Maya's other renderers, not Cycles.


5. Known limitations
--------------------

- Only through the "Maya 2026 (Cycles)" shortcut (USD 0.25.5); not with Maya's default USD 0.24.11.
- Viewport rendering only (see section 4).
- In scenes with file textures, a Cycles viewport restarts once about 3 seconds after it starts (this
  makes sure the textures get their UVs). This is expected.
- Not translated yet (they render with their attribute values only): ramp, layeredShader,
  layeredTexture, plusMinusAverage, aiStandardHair, Maya displacement nodes.
- No OSL (the Cycles Script node does not work) and no OpenVDB volumes. Volume shaders on meshes may
  render nothing.
- Cycles shader nodes look grey in Maya's own viewport (Viewport 2.0) and in other renderers.
- USD cameras inside a USD stage have no depth of field in the viewport.
- Selection highlights, wireframes and manipulators are not drawn in the Cycles render itself.
- A scene saved with Cycles shader nodes opens in a Maya without Cycles with "unknown node" warnings;
  Maya keeps the nodes, and they work again in the Cycles shortcut.
- GPU memory: other programs using the GPU (games, other 3D apps, browsers) leave less for Cycles.
  If the viewport stays black on a big scene, close them or switch the device to CPU in Render Settings.


6. Reporting a problem
----------------------

Please send:
- What you did and what happened (a screenshot or screen recording helps a lot).
- The scene, if you can share it (or a small scene that shows the problem).
- The file BUILD_INFO.txt from the install folder (it says which build you have).
- The Maya log: maya_output.txt in the install folder
  (default C:\Users\<you>\AppData\Local\maCycles\maya_output.txt). The Cycles shortcut writes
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
   (default C:\Users\<you>\AppData\Local\maCycles; type %LOCALAPPDATA%\maCycles in the Explorer
   address bar).
It removes the shortcuts and the Maya module file (or puts back what was there before) and deletes
the install folder. Scenes you made keep their Cycles settings and nodes.


8. Licenses
-----------

Cycles is licensed under the Apache License 2.0. The third-party components and their licenses are
listed in THIRD_PARTY_NOTICES.txt; the license texts are in the "licenses" folder and in
usd-0.25.5\license. Not affiliated with or endorsed by the Blender Foundation, Autodesk or NVIDIA.
Maya and MayaUSD are not included and are licensed by Autodesk.

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Final renders with Cycles: Maya's Render View, image sequences and batch renders.

Frames render through mayaHydra like the Cycles viewport (the same Hydra scene from Maya,
materials, lights, world and render settings), offscreen with ogsRender and mayaHydra's Cycles
render override, which also works in batch mode without a display. Maya's renderer "cycles" (Render
Settings "Render Using", the Render buttons, `Render -r cycles`) calls the procedures below.

final_frame.py renders the frames. Batch renders write the color AOV themselves
(delegate.pixels), since mayabatch's OpenGL context composites nothing.
"""

import ctypes
import os
import re
import sys
import time
from contextlib import contextmanager

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel

from . import GLOBALS, final_frame, motion
# render_frame and final_settings: part of this module's interface for scripts.
from .final_frame import DENOISE, SAMPLES, Cancelled, ensure_final_globals, final_settings, \
    render_frame

NAME = 'cycles'
_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_float)


# The delegate

def _delegate():
    """hdCycles.dll once mayaHydra has loaded it, else None."""
    kernel32 = ctypes.windll.kernel32
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    handle = kernel32.GetModuleHandleW('hdCycles.dll')
    if not handle:
        return None
    dll = ctypes.CDLL('hdCycles.dll', handle=handle)
    if not hasattr(dll, 'HdCyclesSetRenderCallback'):
        raise RuntimeError('Cycles: this hdCycles.dll cannot render final frames, update maCycles')
    dll.HdCyclesSetRenderCallback.argtypes = [_CALLBACK]
    if hasattr(dll, 'HdCyclesRenderPixels'):
        dll.HdCyclesRenderPixels.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                             ctypes.POINTER(ctypes.c_int)]
        dll.HdCyclesWriteImage.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int,
                                           ctypes.c_int]
    return dll


def stop():
    """Stop the Cycles render: it pauses where it is, the next draw (e.g. a viewport's) renders
    again. False with a delegate that cannot."""
    dll = _delegate()
    return bool(dll and hasattr(dll, 'HdCyclesStopRender') and dll.HdCyclesStopRender())


def progress():
    """(state, sample, samples, progress) of the newest Cycles render: state 1 when it is done,
    0 while it renders, -1 without a render."""
    dll = _delegate()
    if not dll:
        return (-1, 0, 0, 0.0)
    sample, samples, fraction = ctypes.c_int(), ctypes.c_int(), ctypes.c_float()
    state = dll.HdCyclesRenderProgress(ctypes.byref(sample), ctypes.byref(samples),
                                       ctypes.byref(fraction))
    return (state, sample.value, samples.value, fraction.value)


# Cameras, frames and output

def _camera_transform(camera):
    if cmds.nodeType(camera) == 'camera':
        return cmds.listRelatives(camera, parent=True, fullPath=True)[0]
    return camera


def renderable_cameras():
    return [cmds.listRelatives(c, parent=True, fullPath=True)[0]
            for c in cmds.ls(type='camera', long=True) or []
            if cmds.getAttr(c + '.renderable')]


def resolution():
    return (cmds.getAttr('defaultResolution.width'), cmds.getAttr('defaultResolution.height'))


def frames():
    """Frames of the render settings: the animation range, or the current frame."""
    if not cmds.getAttr('defaultRenderGlobals.animation'):
        return [cmds.currentTime(query=True)]
    start = cmds.getAttr('defaultRenderGlobals.startFrame')
    end = cmds.getAttr('defaultRenderGlobals.endFrame')
    step = cmds.getAttr('defaultRenderGlobals.byFrame') or 1.0
    result = []
    frame = start
    while frame <= end + 1e-6:
        result.append(frame)
        frame += step
    return result


def _prepare_scene():
    """What the viewport keeps up to date with callbacks: material documents, scene settings."""
    from . import materials, settings
    if materials.enabled():
        materials.sync_all()
    settings.sync_scene()


# Batch: Render -r cycles, Maya's Batch Render, mayapy

def batch_environment():
    """The environment of the delegate in batch mode, before mayaHydra loads it."""
    # The delegate renders into CPU buffers: its display driver cannot draw offscreen.
    os.environ['HDCYCLES_DISPLAY_DRIVER'] = '0'
    # Render -device sets it with MEL putenv, which Python's environment does not see.
    device = mel.eval('getenv "CYCLES_DEVICE"')
    if device:
        os.environ['CYCLES_DEVICE'] = device


def batch_render(option=None):
    """commandRenderProcedure and batchRenderProcedure of the renderer: the frames of the render
    settings for each renderable camera of the current render layer (mayaBatchRenderProcedure
    calls it once per layer with " -layer <name> ..."), to the image files of the render
    settings."""
    if option is None:
        option = mel.eval('global string $maCyclesBatchOption; $tmp = $maCyclesBatchOption')
    match = re.search(r'-layer\s+(\S+)', option or '')
    layer = match.group(1) if match else None
    batch_environment()
    _prepare_scene()
    cameras = renderable_cameras()
    if not cameras:
        raise RuntimeError('Cycles: no renderable camera')
    width, height = resolution()
    flags = {'layer': layer} if layer else {}

    def render_image(frame, camera):
        start = time.time()
        last = [start]

        def report(sample, samples, fraction):
            if time.time() - last[0] > 5.0:
                last[0] = time.time()
                _log('Cycles: frame %g %s: sample %d/%d' % (frame, camera, sample, samples))
            return False

        path = final_frame.render(camera, width, height, report, write=write_image, batch=True,
                                  **flags)
        _log('Cycles: frame %g %s: %s (%.1f s)' % (frame, camera, path, time.time() - start))

    # The time stays at the last frame: going back would evaluate the scene once more per layer.
    final_frame.render_frames(frames(), cameras, render_image, _log, restore_time=False)


def _log(text):
    sys.__stdout__.write(text + '\n')
    sys.__stdout__.flush()


def release():
    """Free mayaHydra's render delegate: a new scene, which mayaHydra clears its render index
    for. Process exit with the delegate alive crashes in static destructors."""
    cmds.file(new=True, force=True)


def _pixels():
    """Cycles' color AOV as a numpy array (height, width, RGBA), rows bottom-up, linear."""
    import numpy
    dll = _delegate()
    if not dll or not hasattr(dll, 'HdCyclesRenderPixels'):
        raise RuntimeError('Cycles: this hdCycles.dll cannot write batch images, update maCycles')
    width, height = ctypes.c_int(), ctypes.c_int()
    dll.HdCyclesRenderPixels(None, ctypes.byref(width), ctypes.byref(height))
    pixels = numpy.zeros((height.value, width.value, 4), numpy.float32)
    if not pixels.size or not dll.HdCyclesRenderPixels(
            pixels.ctypes.data, ctypes.byref(width), ctypes.byref(height)):
        raise RuntimeError('Cycles: no image to write')
    return pixels


def _ocio_config():
    path = cmds.colorManagementPrefs(query=True, configFilePath=True)
    if not path or not cmds.colorManagementPrefs(query=True, cmConfigFileEnabled=True):
        path = '<MAYA_RESOURCES>/OCIO-configs/Maya2022-default/config.ocio'
    resources = os.path.join(os.environ['MAYA_LOCATION'], 'resources')
    return os.path.expandvars(path.replace('<MAYA_RESOURCES>', resources))


def _output_transform(pixels):
    """Maya's color management of rendered images, in place: the output transform of the
    renderer (Color Management: Apply Output Transform to Renderer) from the rendering space,
    else the rendering space values as they are."""
    if not cmds.colorManagementPrefs(query=True, cmEnabled=True) or not cmds.colorManagementPrefs(
            query=True, outputTransformEnabled=True, outputTarget='renderer'):
        return
    import PyOpenColorIO as ocio
    config = ocio.Config.CreateFromFile(_ocio_config())
    source = cmds.colorManagementPrefs(query=True, renderingSpaceName=True)
    if cmds.colorManagementPrefs(query=True, outputUseViewTransform=True,
                                 outputTarget='renderer'):
        target = cmds.colorManagementPrefs(query=True, viewTransformName=True)
    else:
        target = cmds.colorManagementPrefs(query=True, outputTransformName=True,
                                           outputTarget='renderer')
    # Maya names OCIO v2 views "<view> (<display>)"; legacy configs have output color spaces.
    match = re.match(r'(.+) \((.+)\)$', target)
    if config.getColorSpace(target) or not match:
        processor = config.getProcessor(source, target)
    else:
        processor = config.getProcessor(source, match.group(2), match.group(1),
                                        ocio.TRANSFORM_DIR_FORWARD)
    processor.getDefaultCPUProcessor().applyRGBA(pixels)


def write_image(path):
    """Write the Cycles render over ogsRender's image, in its file format: floats for OpenEXR,
    else 8 bits per channel after Maya's output transform. mayabatch's OpenGL context (core
    profile) composites nothing into ogsRender's images; mayapy's does, but the same code writes
    them, so that both write the same."""
    import numpy
    pixels = _pixels()
    height, width = pixels.shape[:2]
    _output_transform(pixels)
    ext = os.path.splitext(path)[1].lower().lstrip('.')
    if ext == 'exr':
        # MImage fails on float EXR: the delegate's OpenImageIO writes them.
        dll = _delegate()
        if not dll.HdCyclesWriteImage(path.encode(), pixels.ctypes.data, width, height):
            raise RuntimeError('Cycles: cannot write %s' % path)
        return
    data = (numpy.clip(pixels, 0.0, 1.0) * 255.0 + 0.5).astype(numpy.uint8)
    image = om.MImage()
    image.create(width, height, 4, om.MImage.kByte)
    image.setRGBA(True)
    ctypes.memmove(image.pixels(), data.ctypes.data, data.nbytes)
    image.writeToFile(path, {'jpeg': 'jpg', 'tiff': 'tif'}.get(ext, ext))


def main(argv=None):
    """mayapy -m maCycles.render <scene> [-proj dir] [-rd dir] [-s frame] [-e frame] [-cam name]
    [-layer name]: a batch render without the Maya GUI, like Render -r cycles (the maCycles
    module on MAYA_MODULE_PATH, MULTI_USD_VERSION=0.25.5, PYTHONPATH with its scripts folder)."""
    import argparse
    parser = argparse.ArgumentParser(prog='mayapy -m maCycles.render')
    parser.add_argument('scene')
    parser.add_argument('-proj', help='project folder')
    parser.add_argument('-rd', help='folder of the images')
    parser.add_argument('-s', type=float, help='start frame')
    parser.add_argument('-e', type=float, help='end frame')
    parser.add_argument('-cam', help='the camera to render (else the renderable ones)')
    parser.add_argument('-layer', help='render layer name for the image names')
    args = parser.parse_args(argv)
    code = 1
    try:
        import maya.standalone
        maya.standalone.initialize()
        cmds.loadPlugin('maCycles')
        from maCycles import render
        if args.proj:
            cmds.workspace(args.proj, openWorkspace=True)
        cmds.file(args.scene, open=True, force=True)
        if args.rd:
            cmds.workspace(fileRule=('images', args.rd.replace('\\', '/')))
        if args.s is not None or args.e is not None:
            cmds.setAttr('defaultRenderGlobals.animation', 1)
            for flag, attr in ((args.s, 'startFrame'), (args.e, 'endFrame')):
                if flag is not None:
                    cmds.setAttr('defaultRenderGlobals.' + attr, flag)
        if args.cam:
            mel.eval('makeCameraRenderable("%s")' % args.cam)
        render.batch_render(' -layer %s' % args.layer if args.layer else '')
        render.release()
        code = 0
    except Exception:
        import traceback
        traceback.print_exc()
    sys.stdout.flush()
    sys.stderr.flush()
    # Not a normal exit: static destructors of mayaHydra and the delegate crash at process exit.
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.TerminateProcess(ctypes.c_void_p(kernel32.GetCurrentProcess()), code)


if __name__ == '__main__':
    main()


# GUI: Render View

RENDER_VIEW = 'renderView'
# Called with the image path at each progressive update of a GUI render (tests).
UPDATE_HOOKS = []

@contextmanager
def _progress_bar(status):
    bar = mel.eval('$tmp = $gMainProgressBar')
    cmds.progressBar(bar, edit=True, beginProgress=True, isInterruptable=True, status=status,
                     maxValue=1000)
    try:
        yield bar
    finally:
        cmds.progressBar(bar, edit=True, endProgress=True)


def _caption(text):
    if cmds.renderWindowEditor(RENDER_VIEW, exists=True):
        cmds.renderWindowEditor(RENDER_VIEW, edit=True, pcaption=text)


def _gui_render(camera, width, height, status):
    """A final render into the Render View, which shows the image while Cycles renders."""
    start = time.time()
    caption = [status]
    with _progress_bar(status) as bar:
        def report(sample, samples, fraction):
            caption[0] = '%s: sample %d/%d, %.0f s' % (status, sample, samples,
                                                       time.time() - start)
            cmds.progressBar(bar, edit=True, progress=int(fraction * 1000), status=caption[0])
            return cmds.progressBar(bar, query=True, isCancelled=True)

        def progressive(path):
            _caption(caption[0] + '  (Esc stops)')
            for hook in UPDATE_HOOKS:
                hook(path)

        try:
            path = final_frame.render(camera, width, height, report, progressive)
        except Cancelled:
            _caption(caption[0] + '  (stopped)')
            raise
        _caption('%s: %.1f s' % (status, time.time() - start))
        return path


def current_camera():
    """The camera of the model panel with focus, else the first renderable camera."""
    panel = cmds.getPanel(withFocus=True)
    if panel and cmds.getPanel(typeOf=panel) == 'modelPanel':
        return _camera_transform(cmds.modelEditor(panel, query=True, camera=True))
    cameras = renderable_cameras()
    return cameras[0] if cameras else 'persp'


def render_view(width=None, height=None, camera=None):
    """Render the current frame into the Render View, return the image path."""
    camera = _camera_transform(camera) if camera else current_camera()
    if not width or not height:
        width, height = resolution()
    _prepare_scene()
    mel.eval('RenderViewWindow')
    start = time.time()
    try:
        # Cycles views share mayaHydra's render delegate: they render again afterwards.
        path = _gui_render(camera, width, height, 'Cycles %s' % camera.split('|')[-1])
    except Cancelled:
        om.MGlobal.displayWarning('Cycles: render cancelled')
        return None
    om.MGlobal.displayInfo('Cycles: rendered %s in %.1f s' % (camera, time.time() - start))
    return path


def render_sequence(*_):
    """The frames of the render settings for each renderable camera to image files, shown in
    the Render View: like Render -r cycles, in this Maya."""
    _prepare_scene()
    cameras = renderable_cameras() or [current_camera()]
    width, height = resolution()
    mel.eval('RenderViewWindow')

    def render_image(frame, camera):
        path = _keep(_gui_render(camera, width, height, 'Cycles frame %g' % frame))
        om.MGlobal.displayInfo('Cycles: frame %g %s: %s' % (frame, camera, path))

    try:
        final_frame.render_frames(frames(), cameras, render_image, om.MGlobal.displayInfo)
    except Cancelled:
        om.MGlobal.displayWarning('Cycles: render cancelled')


def _keep(path):
    """ogsRender in the GUI writes to the images/tmp folder, which Maya empties: copy the image
    to the images folder, where batch renders write it."""
    import shutil
    images = cmds.workspace(expandName=cmds.workspace(fileRuleEntry='images') or 'images')
    tmp = images.rstrip('/') + '/tmp/'
    path = path.replace('\\', '/') if path else path
    if not path or not path.startswith(tmp):
        return path
    target = images.rstrip('/') + '/' + path[len(tmp):]
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(path, target)
    return target


# The Maya renderer

MEL = '''
global proc maCyclesRender(int $width, int $height, int $doShadows, int $doGlow,
                           string $camera, string $option)
{
    python("import maCycles.render; maCycles.render.render_view(" + $width + ", " + $height
           + ", '" + $camera + "')");
}
global proc maCyclesBatchRender(string $option)
{
    global string $maCyclesBatchOption;
    $maCyclesBatchOption = $option;
    python("import maCycles.render; maCycles.render.batch_render()");
}
global proc maCyclesRenderSequence()
{
    python("import maCycles.render; maCycles.render.render_sequence()");
}
global proc maCyclesCreateGlobalsTab()
{
    python("import maCycles.render; maCycles.render.create_tab()");
}
global proc maCyclesUpdateGlobalsTab() {}
'''


def final_controls():
    """The Final Render settings, in the current layout."""
    ensure_final_globals()
    cmds.frameLayout(label='Final Render', collapsable=True, marginWidth=6, marginHeight=4)
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, SAMPLES), label='Samples')
    cmds.attrControlGrp(attribute='%s.%s' % (GLOBALS, DENOISE), label='Denoise')
    cmds.text(label='Render View, Render Sequence and batch renders (Render -r cycles). The other '
                    'settings apply to them too.', align='left', wordWrap=True)
    cmds.setParent('..')
    motion.controls()
    from . import aovs
    aovs.controls()


def create_tab():
    """The Cycles tab of Maya's Render Settings window: the final render settings and the Cycles
    render settings window."""
    from . import settings
    cmds.columnLayout('maCyclesGlobalsTab', adjustableColumn=True)
    final_controls()
    cmds.button(label='Cycles Render Settings...', command=settings.show)
    cmds.setParent('..')


def _add_menu_items():
    from .settings import MENU
    if cmds.about(batch=True) or not cmds.menu(MENU, exists=True):
        return
    cmds.setParent(MENU, menu=True)
    cmds.menuItem(divider=True)
    cmds.menuItem(label='Render Current Frame', command=lambda *_: render_view(),
                  annotation='Final render of the current frame into the Render View')
    cmds.menuItem(label='Render Sequence', command=render_sequence,
                  annotation='Final render of the frame range of the render settings to image '
                             'files')
    from . import bake
    cmds.menuItem(label='Bake Textures...', command=bake.show,
                  annotation='Bake a mesh to texture files in its UV space')


def register():
    _add_menu_items()
    mel.eval(MEL)
    if cmds.renderer(NAME, exists=True):
        cmds.renderer(NAME, unregisterRenderer=True)
    cmds.renderer(NAME, rendererUIName='Cycles',
                  renderProcedure='maCyclesRender',
                  commandRenderProcedure='maCyclesBatchRender',
                  batchRenderProcedure='maCyclesBatchRender',
                  renderSequenceProcedure='maCyclesRenderSequence',
                  cancelBatchRenderProcedure='batchRender',
                  showBatchRenderProcedure='batchRender -showImage true')
    cmds.renderer(NAME, edit=True, addGlobalsTab=('Common', 'createMayaSoftwareCommonGlobalsTab',
                                                  'updateMayaSoftwareCommonGlobalsTab'))
    cmds.renderer(NAME, edit=True, addGlobalsTab=('Cycles', 'maCyclesCreateGlobalsTab',
                                                  'maCyclesUpdateGlobalsTab'))
    cmds.renderer(NAME, edit=True, addGlobalsNode='defaultRenderGlobals')
    cmds.renderer(NAME, edit=True, addGlobalsNode='defaultResolution')


def deregister():
    if cmds.renderer(NAME, exists=True):
        if cmds.getAttr('defaultRenderGlobals.currentRenderer') == NAME:
            cmds.setAttr('defaultRenderGlobals.currentRenderer', 'mayaHardware2', type='string')
        cmds.renderer(NAME, unregisterRenderer=True)

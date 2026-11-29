# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Final renders with Cycles: Maya's Render View, image sequences and batch renders.

Frames render through mayaHydra like the Cycles viewport (the same Hydra scene from Maya,
materials, lights, world and render settings), offscreen with ogsRender and mayaHydra's Cycles
render override, which also works in batch mode without a display. Maya's renderer "cycles" (Render
Settings "Render Using", the Render buttons, `Render -r cycles`) calls the procedures below.

ogsRender draws once, while Cycles renders in its own thread: hdCycles.dll exports two functions
for hosts like this one, called with ctypes. HdCyclesSetRenderCallback makes a draw render to
completion, calling back with the progress (which can cancel), and HdCyclesRenderProgress tells
whether the frame is done or needs another draw (a resync after the first sync of a scene).
Final renders use the final sample count and denoising of the Cycles render settings, and the
depth of field of the render camera.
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

from . import GLOBALS, OVERRIDE, ensure_globals, get_setting, motion, overrides, set_setting

NAME = 'cycles'
SAMPLES = 'maCyclesFinalSamples'
DENOISE = 'maCyclesFinalDenoise'
VIEWPORT = 'houdini:viewport'
# Background session for batch renders (a delegate setting of new sessions only).
RENDER_MODE = 'renderMode'
# Draws of one frame before giving up (render_frame).
MAX_DRAWS = 6

_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_float)


class Cancelled(Exception):
    pass


# Final render settings

def ensure_final_globals():
    """The final sample count and denoising, attributes of defaultRenderGlobals (saved with the
    scene, like mayaHydra's render settings)."""
    if not cmds.attributeQuery(SAMPLES, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=SAMPLES, niceName='Final Samples', attributeType='long',
                     minValue=1, softMaxValue=4096, defaultValue=256)
    if not cmds.attributeQuery(DENOISE, node=GLOBALS, exists=True):
        cmds.addAttr(GLOBALS, longName=DENOISE, niceName='Final Denoise', attributeType='bool',
                     defaultValue=True)


def _camera_dof(camera):
    from .viewport import dof
    selection = om.MSelectionList()
    selection.add(camera)
    path = selection.getDagPath(0)
    path.extendToShape()
    return dof(path)


@contextmanager
def final_settings(camera, batch=False):
    """Final samples, denoising and the render camera's depth of field for the delegate, and its
    final-frame path (houdini:viewport off: tiles, denoising at the end, final adaptive sampling
    and denoiser settings), the viewport settings again afterwards. Not in the undo queue.
    batch: a background session (renderMode batch), which only applies to a new delegate."""
    if not ensure_globals():
        raise RuntimeError('Cycles: mayaHydra is not loaded')
    ensure_final_globals()
    aperture, focus = _camera_dof(camera)
    values = {
        'cycles:samples': cmds.getAttr('%s.%s' % (GLOBALS, SAMPLES)),
        'cycles:integrator:use_denoise': bool(cmds.getAttr('%s.%s' % (GLOBALS, DENOISE))),
        'cycles:camera:aperture_size': aperture,
        'cycles:camera:focal_distance': focus,
    }
    from . import attr_name
    if cmds.attributeQuery(attr_name(VIEWPORT), node=GLOBALS, exists=True):
        values[VIEWPORT] = False
    if batch and cmds.attributeQuery(attr_name(RENDER_MODE), node=GLOBALS, exists=True):
        values[RENDER_MODE] = 'batch'
    undo = cmds.undoInfo(query=True, stateWithoutFlush=True)
    cmds.undoInfo(stateWithoutFlush=False)
    old = {key: get_setting(key) for key in values}
    try:
        for key, value in values.items():
            set_setting(key, value)
        yield
    finally:
        for key, value in old.items():
            set_setting(key, value)
        cmds.undoInfo(stateWithoutFlush=undo)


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
    return dll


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


def render_frame(camera, width, height, report, **flags):
    """Render the current frame with ogsRender until Cycles is done, return the image path.

    report(sample, samples, fraction) is called about every 0.1 s while Cycles renders and
    returns True to cancel (Cancelled is raised). flags go to ogsRender (layer, noRenderView).

    mayaHydra applies some changes one draw late (a new camera, a new frame): a draw that
    rendered is followed by another one, until a draw finds the render done and unchanged. The
    first draw does not wait, so that the late changes come before the render that waits.
    """
    state = {'cancelled': False, 'rendered': False}

    def callback(sample, samples, fraction):
        state['rendered'] = True
        try:
            if report(sample, samples, fraction):
                state['cancelled'] = True
        except Exception as e:  # Exceptions cannot cross the delegate.
            om.MGlobal.displayWarning('Cycles: %s' % e)
            state['cancelled'] = True
        return 1 if state['cancelled'] else 0

    # Keep the ctypes function alive while the delegate holds it.
    callback = _CALLBACK(callback)
    cmds.ogsRender(edit=True, activeRenderOverride=OVERRIDE)
    path = None
    try:
        for draw in range(MAX_DRAWS):
            # mayaHydra loads hdCycles.dll at its first draw: set the callback before each one.
            dll = _delegate()
            if dll:
                dll.HdCyclesSetRenderCallback(callback if draw else _CALLBACK(0))
                # Light and object settings, before the draw that renders.
                overrides.push(refresh=False)
            state['rendered'] = False
            path = cmds.ogsRender(camera=camera, width=width, height=height, currentFrame=True,
                                  **flags)
            if state['cancelled']:
                raise Cancelled()
            if draw and dll and not state['rendered'] and progress()[0] == 1:
                return path
        om.MGlobal.displayWarning('Cycles: the render of %s did not finish' % camera)
        return path
    finally:
        dll = _delegate()
        if dll:
            dll.HdCyclesSetRenderCallback(_CALLBACK(0))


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

def batch_render(option=None):
    """commandRenderProcedure and batchRenderProcedure of the renderer: the frames of the render
    settings for each renderable camera of the current render layer (mayaBatchRenderProcedure
    calls it once per layer with " -layer <name> ..."), to the image files of the render
    settings."""
    if option is None:
        option = mel.eval('global string $maCyclesBatchOption; $tmp = $maCyclesBatchOption')
    match = re.search(r'-layer\s+(\S+)', option or '')
    layer = match.group(1) if match else None
    if os.path.basename(sys.executable).lower().startswith('mayabatch'):
        _render_in_mayapy(layer)
        return
    # The delegate renders into CPU buffers: its display driver cannot draw offscreen.
    os.environ['HDCYCLES_DISPLAY_DRIVER'] = '0'
    _prepare_scene()
    cameras = renderable_cameras()
    if not cameras:
        raise RuntimeError('Cycles: no renderable camera')
    width, height = resolution()
    flags = {'layer': layer} if layer else {}
    from . import aovs
    with aovs.final_aovs() as write_aovs:
        for frame in frames():
            cmds.currentTime(frame)
            for camera in cameras:
                start = time.time()
                last = [start]

                def report(sample, samples, fraction):
                    if time.time() - last[0] > 5.0:
                        last[0] = time.time()
                        _log('Cycles: frame %g %s: sample %d/%d' % (frame, camera, sample,
                                                                    samples))
                    return False

                with final_settings(camera, batch=True), \
                        motion.blur(camera, width, height, flags):
                    path = render_frame(camera, width, height, report, **flags)
                _log('Cycles: frame %g %s: %s (%.1f s)' % (frame, camera, path,
                                                          time.time() - start))
                for aov_path in write_aovs(camera, frame):
                    _log('Cycles: frame %g %s: AOVs %s' % (frame, camera, aov_path))


def _log(text):
    sys.__stdout__.write(text + '\n')
    sys.__stdout__.flush()


def release():
    """Free mayaHydra's render delegate: a new scene, which mayaHydra clears its render index
    for. Process exit with the delegate alive crashes in static destructors."""
    cmds.file(new=True, force=True)


def _render_in_mayapy(layer):
    """Render -r cycles runs mayabatch, whose offscreen OpenGL context gives mayaHydra empty
    images (also with Storm; mayapy's works): render a copy of the scene, as the Render flags
    left it, with mayapy (main() below) and pass its log on."""
    import shutil
    import subprocess
    import tempfile
    folder = tempfile.mkdtemp(prefix='maCycles')
    scene = os.path.join(folder, 'scene.mb').replace('\\', '/')
    name = cmds.file(query=True, sceneName=True)
    cmds.file(rename=scene)
    try:
        cmds.file(save=True, type='mayaBinary', force=True)
    finally:
        cmds.file(rename=name)
    images = cmds.workspace(expandName=cmds.workspace(fileRuleEntry='images') or 'images')
    command = [os.path.join(os.environ['MAYA_LOCATION'], 'bin', 'mayapy.exe'), '-m',
               'maCycles.render', scene, '-proj', cmds.workspace(query=True, rootDirectory=True),
               '-rd', images]
    if layer:
        command += ['-layer', layer]
    env = dict(os.environ)
    # Render -device sets it with MEL putenv, which os.environ does not see.
    device = mel.eval('getenv "CYCLES_DEVICE"')
    if device:
        env['CYCLES_DEVICE'] = device
    env['PYTHONPATH'] = os.pathsep.join([os.path.dirname(os.path.dirname(__file__)),
                                         env.get('PYTHONPATH', '')])
    _log('Cycles: rendering in mayapy: %s' % ' '.join(command))
    try:
        process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, errors='replace')
        for line in process.stdout:
            # Maya's start up and mayaHydra's warnings are in this log already.
            if line.startswith(('Cycles:', 'Error', 'Traceback', '  ')):
                _log(line.rstrip())
        if process.wait() != 0:
            raise RuntimeError('Cycles: mayapy render failed (exit %d)' % process.returncode)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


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

@contextmanager
def _progress_bar(status):
    bar = mel.eval('$tmp = $gMainProgressBar')
    cmds.progressBar(bar, edit=True, beginProgress=True, isInterruptable=True, status=status,
                     maxValue=1000)
    try:
        yield bar
    finally:
        cmds.progressBar(bar, edit=True, endProgress=True)


def _gui_render(camera, width, height, status):
    with _progress_bar(status) as bar:
        def report(sample, samples, fraction):
            cmds.progressBar(bar, edit=True, progress=int(fraction * 1000),
                             status='%s: sample %d/%d' % (status, sample, samples))
            return cmds.progressBar(bar, query=True, isCancelled=True)

        with final_settings(camera), motion.blur(camera, width, height):
            return render_frame(camera, width, height, report)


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
    current = cmds.currentTime(query=True)
    mel.eval('RenderViewWindow')
    from . import aovs
    try:
        with aovs.final_aovs() as write_aovs:
            for frame in frames():
                cmds.currentTime(frame)
                for camera in cameras:
                    path = _keep(_gui_render(camera, width, height, 'Cycles frame %g' % frame))
                    om.MGlobal.displayInfo('Cycles: frame %g %s: %s' % (frame, camera, path))
                    for aov_path in write_aovs(camera, frame):
                        om.MGlobal.displayInfo('Cycles: frame %g %s: AOVs %s'
                                               % (frame, camera, aov_path))
    except Cancelled:
        om.MGlobal.displayWarning('Cycles: render cancelled')
    finally:
        cmds.currentTime(current)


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

# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Light Mixer: a slider per light group for the viewport light mix.

The delegate shows the beauty plus (weight - 1) times each light group while a slider moves,
without a restart, and renders the lights with the weights once the edits settle. The weights are
the render setting cycles:viewport_light_mix_weights ("key=1.5 fill=0.4"), saved with the scene.
Viewports only: final renders use the lights as they are.
"""

import math

import maya.cmds as cmds

from . import ensure_globals, get_setting, overrides, set_setting

WINDOW = 'maCyclesLightMixer'
ENABLE = 'cycles:viewport_light_mix'
WEIGHTS = 'cycles:viewport_light_mix_weights'


def parse_weights(text):
    """{group: weight} of a weights setting, like the delegate's ParseLightMixWeights."""
    weights = {}
    for entry in (text or '').replace(',', ' ').split():
        group, _, value = entry.rpartition('=')
        try:
            weight = float(value)
        except ValueError:
            continue
        if group and math.isfinite(weight):
            weights[group] = weight
    return weights


def format_weights(weights):
    """The weights setting of {group: weight}. Weight 1 is the default, left out."""
    return ' '.join('%s=%g' % item for item in sorted(weights.items()) if item[1] != 1.0)


def valid_group(group):
    """Whether the weights setting can name the group."""
    return not any(c.isspace() or c in ',=' for c in group)


def light_groups():
    """The light groups of the scene's lights and objects (Cycles Light Group, Arnold's AOV Light
    Group), sorted."""
    return sorted({value for settings in overrides.overrides().values()
                   for key, value in settings.items() if key.endswith(':lightgroup')})


def _set(key, value):
    """Not in the undo queue: a drag would fill it, and undo does not reach the delegate."""
    undo = cmds.undoInfo(query=True, stateWithoutFlush=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        set_setting(key, value)
    finally:
        cmds.undoInfo(stateWithoutFlush=undo)
    cmds.refresh()


def set_weight(group, weight):
    weights = parse_weights(get_setting(WEIGHTS))
    weights[group] = weight
    _set(WEIGHTS, format_weights(weights))


def _reset(*_):
    _set(WEIGHTS, '')
    show()


def show(*_):
    """Open the Light Mixer (again: with the light groups of the scene now)."""
    if not ensure_globals():
        cmds.warning('Cycles: mayaHydra is not loaded')
        return
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    cmds.window(WINDOW, title='Cycles Light Mixer', width=430)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=4)
    cmds.checkBoxGrp(label='Light Mix', value1=bool(get_setting(ENABLE)),
                     changeCommand=lambda on: _set(ENABLE, bool(on)),
                     annotation='Mix the light groups in the Cycles viewports (one restart)')
    weights = parse_weights(get_setting(WEIGHTS))
    groups = light_groups()
    for group in groups:
        valid = valid_group(group)
        change = lambda value, group=group: set_weight(group, value)  # noqa: E731
        cmds.floatSliderGrp(label=group, field=True, minValue=0.0, maxValue=4.0,
                            fieldMinValue=0.0, fieldMaxValue=1000.0, precision=3,
                            value=weights.get(group, 1.0), enable=valid,
                            dragCommand=change, changeCommand=change,
                            annotation='' if valid else 'The mix cannot name a light group with '
                                                        'spaces, commas or "=": rename it')
    if not groups:
        cmds.text(label='No light groups: set Light Group in the Cycles section of the '
                        "lights' Attribute Editor, then press Refresh.", align='left')
    cmds.text(label='Cycles viewports only: final renders use the lights as they are.',
              align='left')
    cmds.rowLayout(numberOfColumns=2)
    cmds.button(label='Refresh', command=show, annotation='List the light groups again')
    cmds.button(label='Reset', command=_reset, annotation='Every weight 1')
    cmds.setParent('..')
    cmds.showWindow(WINDOW)

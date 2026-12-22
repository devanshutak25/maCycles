# SPDX-FileCopyrightText: 2026 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

"""Maya callbacks that follow the scene: registration and removal, node identity and one deferred
run for many changes. Materials, light and object settings and viewport cameras add which nodes
they watch, with which callback, and what the run does.
"""

import threading

import maya.api.OpenMaya as om

from . import defer


def remove(callback):
    try:
        om.MMessage.removeCallback(callback)
    except RuntimeError:
        pass


class Watcher(object):
    def __init__(self):
        self.callbacks = []  # of the scene
        self.watched = {}  # handle hashes -> (handles, callback)
        self.dirty = {}  # handle hash -> handle
        self.rescan = False
        self.scheduled = False

    # For the subclasses

    def add_callbacks(self):
        """Register callbacks besides the scene messages, their ids."""
        return []

    def trigger(self, node, *others):
        """Register the callback of a watched node (handles, as given to watch), its id."""
        raise NotImplementedError

    def run(self):
        """Handle the changes, called once from the event loop. It can come after stop."""
        raise NotImplementedError

    # Lifecycle

    def start(self):
        if self.callbacks:
            return
        for message in (om.MSceneMessage.kAfterOpen, om.MSceneMessage.kAfterNew,
                        om.MSceneMessage.kAfterImport, om.MSceneMessage.kAfterCreateReference,
                        om.MSceneMessage.kAfterLoadReference,
                        om.MSceneMessage.kAfterUnloadReference,
                        om.MSceneMessage.kAfterRemoveReference):
            self.callbacks.append(om.MSceneMessage.addCallback(message, self.on_scene))
        self.callbacks += self.add_callbacks()
        self.on_scene()

    def stop(self):
        for callback in self.callbacks + [c for _, c in self.watched.values()]:
            remove(callback)
        self.callbacks = []
        self.watched = {}
        self.dirty = {}
        self.rescan = False
        self.scheduled = False

    def on_scene(self, *_):
        """The nodes to watch may have changed."""
        self.rescan = True
        self.schedule()

    def schedule(self, *_):
        if not self.scheduled:
            # Qt timers of other threads never fire: do not wait for that run, a later change
            # queues another.
            self.scheduled = threading.current_thread() is threading.main_thread()
            defer(self._deferred)

    def _deferred(self):
        self.scheduled = False
        self.run()

    # Nodes

    def watch(self, *nodes):
        """Watch the first node, once per combination with the others. The handles when it is
        new, None when it was watched already."""
        handles = [om.MObjectHandle(node) for node in nodes]
        key = tuple(handle.hashCode() for handle in handles)
        if key in self.watched:
            # Maya uses the hash codes of deleted nodes again.
            old, callback = self.watched[key]
            if all(h.isValid() and h.object() == node for h, node in zip(old, nodes)):
                return None
            del self.watched[key]
            remove(callback)
        self.watched[key] = (handles, self.trigger(*handles))
        return handles

    def watch_only(self, items):
        """Watch these (node, others...) and no other nodes, the handles of the new ones."""
        items = list(items)
        keys = {tuple(om.MObjectHandle(node).hashCode() for node in nodes) for nodes in items}
        for key in set(self.watched) - keys:
            remove(self.watched.pop(key)[1])
        return [handles for handles in (self.watch(*nodes) for nodes in items) if handles]

    def mark(self, handle):
        """Remember a changed node for take_dirty: by handle, it can be renamed until then."""
        self.dirty[handle.hashCode()] = handle

    def take_dirty(self):
        """The marked nodes that still exist, no longer marked."""
        dirty, self.dirty = self.dirty, {}
        return [handle.object() for handle in dirty.values() if handle.isValid()]

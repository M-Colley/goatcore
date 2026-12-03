# goat_startup_trace: the last two marks of a stand-up step's start-up trace
# (docs/design/goatbuilder-speed.md, "Where a step's start-up goes"). When the
# run names a trace file in GOAT_STARTUP_TRACE, this appends the time Ansible
# has read the playbook ("playbook") and the time its first task starts
# ("first-task"). It writes a layer's name and the time only, never a task's
# name, a host, an argument or a value. Without the variable it does nothing.
import os
import time

from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
name: goat_startup_trace
type: aggregate
short_description: the stand-up step's start-up trace (layer names and times only)
description:
  - Appends the time the playbook was read and the time its first task starts to the file named in GOAT_STARTUP_TRACE.
"""


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "goat_startup_trace"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self):
        super().__init__()
        self._path = os.environ.get("GOAT_STARTUP_TRACE", "")
        self._first = True

    def _mark(self, layer):
        if not self._path:
            return
        try:
            fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a") as f:
                f.write("%.6f\t%s\n" % (time.time(), layer))
        except OSError:
            # Tracing is best effort: a trace file that cannot be written must not stop the play.
            pass

    def v2_playbook_on_start(self, playbook):
        self._mark("playbook")

    def v2_playbook_on_task_start(self, task, is_conditional):
        if self._first:
            self._first = False
            self._mark("first-task")

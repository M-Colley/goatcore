---
heading: For someone deploying
title: "Changed: every verb shares four output levels, and -v now shows the tools' output"
---

A run now prints, by default, the path of its log, then one line when each phase
starts and one when it ends, with its time. The full output of Ansible and the
scripts no longer streams to the terminal unless you ask for it:

- `-q` shows only failures, and the table keeps only the verdict and the problems.
- `-v` adds the full output of the tools underneath, on stderr. Before this
  change, that output was the default.
- `-vv` adds every command goatbuilder runs and the name and source of each
  setting it reads. Before this change, `-v` showed the commands; use `-vv` for
  that now.
- `GOATBUILDER_LEVEL=quiet|normal|verbose|debug` sets the level when no flag
  does, for a harness that keeps a run's output.

Whatever the level, the whole output goes to the run's log,
`<state>/runs/<id>/output.log` (a `--mock` run's under the system's temporary
directory), and a phase that fails prints the same block: what failed, the lines
that say why, the error catalog's fix, and the log. A run that writes a record
keeps its log beside it; any other run keeps the newest 20 of its verb.
`-o json` and `-o yaml` are unchanged.

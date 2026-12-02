---
heading: For someone deploying
title: "Added: a long phase shows how long it has run, against its usual time, and its current task"
---

At the default output level a phase now prints its usual time on this machine
beside its heading (the median of its last five passes in the run records), and,
once it has run 30 seconds, a running line: how long it has run, its usual time,
`longer than usual` past one and a half times it, and the task Ansible last named
(`TASK [...]`, `PLAY [...]`) or a script's `goatbuilder-task:` line. No other
output reaches that line. On a terminal it is redrawn in place and erased when
the phase ends; in a pipe, a log or at `-v` a new line prints every 30 seconds.
`-q` shows none.

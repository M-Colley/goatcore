---
heading: For someone deploying
title: Added: doctor, status and preflight show the commands they run at -vv and their output at -v
---

A verb that runs checks rather than steps (`doctor`, `status`, `preflight`)
now writes each command it runs to its `output.log` as
`[probe] $ <command>`, with the command's captured output as `[probe] <line>`.
With `-v` the captured output also prints on stderr, indented; with `-vv` the
command prints first, as `  $ <command>`. With `-o json` or `-o yaml` they go
to the log alone, so stdout and stderr together stay one document. The default
level prints what it printed before. Every line is redacted, and the verb's own result is
unchanged.

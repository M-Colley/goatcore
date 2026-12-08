---
heading: For someone deploying
title: Changed: GB-610 prints the line that activates the Python environment it found
---

When `join-node` refuses a run because the `python3` on PATH cannot import
yaml (GB-610), and the interpreter it found that can (Ansible's own) has an
`activate` script beside it, the refusal now prints that line, for example
`. ~/.venvs/<name>/bin/activate` written out in full. Run it in the terminal
and re-run with the same `--from`. (#2820)

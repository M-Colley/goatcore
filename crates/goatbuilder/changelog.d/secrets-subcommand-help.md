---
heading: For someone deploying
title: Fixed: goatbuilder secrets <subcommand> --help prints the usage
---

`goatbuilder secrets init --env <goatnet> --help`, and `-h` or `--help` after
any other `secrets` subcommand, printed "unknown argument --help" and exited
2. It now prints the subcommands' usage, exits 0, and changes nothing. After
`secrets exec --`, a `--help` still belongs to the command being run.
(#1609)

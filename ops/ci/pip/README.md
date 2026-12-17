# CI Python requirement sets

Every `pip install` in `.github/workflows/` installs one of these sets, each package held by its sha256:

```bash
python3 -m pip install --quiet --require-hashes --no-deps -r ops/ci/pip/requirements-ci-python.txt
```

`--require-hashes` refuses any file whose hash is not in the set, and `--no-deps` installs exactly the listed packages, which already include every dependency. `ops/ci/check-pip-installs-hashed.py` fails a workflow install that does neither, unless `ops/ci/pip-installs-unhashed.allow` lists it.

| Set | Holds |
|---|---|
| `requirements-ci-python` | PyYAML, Jinja2, jsonschema, jmespath, pytest and its xdist and timeout plugins, yamllint, yq, cryptography, jsonnet |
| `requirements-ci-ansible-2.20.11` | `ci-python` plus ansible-core 2.20.11, the version deployments run |
| `requirements-ci-ansible-2.20.3` | `ci-python` plus ansible-core 2.20.3 and requests 2.32.3 |
| `requirements-ci-ansible-2.21.3` | `ci-python` plus ansible-core 2.21.3 |
| `requirements-quality-python` | `ops/quality/python/requirements.txt` plus `ci-ansible-2.20.11` |

## Change a set

Edit the `.in` file, then compile its `.txt` from the repository root and commit both:

```bash
uv pip compile --universal --python-version 3.12 --generate-hashes --no-header --quiet \
  ops/ci/pip/requirements-ci-python.in -o ops/ci/pip/requirements-ci-python.txt
```

A set another set includes (`-r` in its `.in`) changes those sets too: compile each of them. `--universal` writes one file that resolves on every Python version and platform the workflows use.

## Add an install to a workflow

Use the smallest set that holds the packages the step needs. A step with a `working-directory` names the set relative to it (`-r ../ci/pip/requirements-ci-python.txt` from `ops/scripts`), or from the checkout root (`-r "$GITHUB_WORKSPACE/ops/ci/pip/requirements-ci-python.txt"`). The check resolves the path from the step's working-directory, as the runner does. A package no set holds goes into the `.in` file of the set that fits, and the set is compiled again.

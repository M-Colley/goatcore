"""One temp folder per pytest run, removed at the end, so tests that call
tempfile.mkdtemp() without a cleanup leave nothing in /tmp.

pytest loads this file for every test under the repository root: tests/,
ops/ and the rest. A run through `python3 -m unittest` does not load it, so
such a run still leaves the folders its tests do not remove (goatbuilder-pr.yml
runs tests/test_deploy_secrets_role_defaults.py that way).

Under pytest-xdist only the main process makes the folder; each worker inherits
it through TMPDIR and makes none of its own, so TMPDIR stays as short as in a
run without workers (a unix socket ansible-core opens below TMPDIR must stay
within the path limit, 103 characters on a Mac)."""
import os
import shutil
import tempfile


def pytest_configure(config):
    if hasattr(config, "workerinput"):  # an xdist worker: TMPDIR is already the run's folder
        return
    before = (os.environ.get("TMPDIR"), tempfile.tempdir)
    run = tempfile.mkdtemp(prefix="pytest-run-")
    os.environ["TMPDIR"] = run
    tempfile.tempdir = run

    def restore():
        tempfile.tempdir = before[1]
        if before[0] is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = before[0]
        shutil.rmtree(run, ignore_errors=True)

    config.add_cleanup(restore)

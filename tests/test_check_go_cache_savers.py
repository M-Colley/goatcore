# SPDX-License-Identifier: Apache-2.0
"""ops/ci/check-go-cache-savers.py: every Go cache key a job asks for has a saver."""
import importlib.util
import os
import pathlib
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_go_cache_savers", ROOT / "ops/ci/check-go-cache-savers.py")
CGS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CGS)

SAVER = """
jobs:
  go:
    runs-on: ubuntu-24.04
    strategy:
      matrix:
        go: ['1.26.12', 'stable']
    steps:
      - uses: ./.github/actions/setup-go-main-cache
        with:
          go-version: ${{ matrix.go }}
          save: 'true'
"""


def repo(tmp_path, **workflows):
    wd = tmp_path / ".github" / "workflows"
    wd.mkdir(parents=True)
    (wd / "actions-cache.yml").write_text(SAVER)
    for name, body in workflows.items():
        (wd / f"{name}.yml").write_text(textwrap.dedent(body))
    return str(tmp_path)


def test_the_repository_has_a_saver_for_every_key():
    assert CGS.problems(str(ROOT)) == []


def test_a_release_no_saver_writes_fails_until_listed(tmp_path):
    r = repo(tmp_path, img="""
        jobs:
          probe:
            runs-on: ubuntu-24.04
            steps:
              - uses: ./.github/actions/setup-go-main-cache
                with:
                  go-version: '1.27.4'
        """)
    got = CGS.problems(r, uncached={})
    assert len(got) == 1 and "img.yml job probe" in got[0] and "Linux/X64/1.27.4" in got[0]
    assert CGS.problems(r, uncached={("img.yml", "probe"): "rare"}) == []


def test_an_arm64_leg_counts_only_when_its_step_runs(tmp_path):
    body = """
        jobs:
          probe:
            strategy:
              matrix:
                include:
                  - arch: amd64
                    runs-on: ubuntu-24.04
                  - arch: arm64
                    runs-on: ubuntu-24.04-arm
            runs-on: ${{ matrix.runs-on }}
            steps:
              - uses: ./.github/actions/setup-go-main-cache
                IFLINE
                with:
                  go-version: '1.26.12'
        """
    gated = repo(tmp_path / "a", p=body.replace("IFLINE", "if: matrix.arch == 'amd64'"))
    assert CGS.problems(gated, uncached={}) == []
    open_ = repo(tmp_path / "b", p=body.replace("IFLINE", ""))
    got = CGS.problems(open_, uncached={})
    assert len(got) == 1 and "Linux/ARM64/1.26.12" in got[0]


def test_go_version_file_reads_the_toolchain_line_first(tmp_path):
    r = repo(tmp_path, m="""
        jobs:
          unit:
            runs-on: ubuntu-24.04
            steps:
              - uses: ./.github/actions/setup-go-main-cache
                with:
                  go-version-file: mod/go.mod
        """)
    (tmp_path / "mod").mkdir()
    (tmp_path / "mod/go.mod").write_text("module x\n\ngo 1.26.12\n")
    assert CGS.problems(r, uncached={}) == []
    (tmp_path / "mod/go.mod").write_text("module x\n\ngo 1.26.12\n\ntoolchain go1.27.4\n")
    assert "Linux/X64/1.27.4" in CGS.problems(r, uncached={})[0]


def test_a_stale_uncached_entry_and_an_unreadable_key_fail(tmp_path):
    r = repo(tmp_path, e="""
        jobs:
          scan:
            runs-on: ubuntu-24.04
            strategy:
              matrix:
                go: ${{ fromJSON(needs.pick.outputs.go) }}
            steps:
              - uses: ./.github/actions/setup-go-main-cache
                with:
                  go-version: ${{ matrix.go }}
        """)
    got = CGS.problems(r, uncached={("gone.yml", "job"): "x"})
    assert any("UNCACHED lists gone.yml job job" in g for g in got)
    assert any("e.yml job scan" in g and "expression" in g for g in got)


def test_matrix_include_and_exclude_expand_as_github_does():
    m = {"matrix": {"os": ["a", "b"], "go": ["1", "2"], "exclude": [{"os": "b", "go": "2"}],
                    "include": [{"os": "a", "extra": "x"}, {"os": "c", "go": "3"}]}}
    got = CGS.expand_matrix(m)
    assert {"os": "a", "go": "1", "extra": "x"} in got and {"os": "a", "go": "2", "extra": "x"} in got
    assert {"os": "b", "go": "2"} not in got and {"os": "c", "go": "3"} in got and len(got) == 4

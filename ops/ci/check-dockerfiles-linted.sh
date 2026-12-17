#!/usr/bin/env bash
# Every Dockerfile in the tree is linted by .github/workflows/hadolint.yml.
#
#   --list       print the Dockerfiles hadolint.yml lints: every tracked file named
#                Dockerfile, Dockerfile.<name> or <name>.Dockerfile
#   (no option)  refuse a tracked file whose first instruction is FROM and that
#                --list leaves out, and a hadolint.yml that does not lint the
#                --list files or whose pull_request paths miss one of the three names
#   --self-test  show that the check refuses such a file
set -euo pipefail

WORKFLOW=.github/workflows/hadolint.yml

listed() {
  git ls-files | grep -E '(^|/)(Dockerfile(\.[^/]*)?|[^/]+\.Dockerfile)$' || true
}

# Tracked files whose first instruction, after comments, blank lines and ARG, is FROM
# (upper case, as hadolint asks; a lower-case `from` is a Python import or a patch header).
by_content() {
  { git ls-files -z | xargs -0 -r grep -lIsE '^[[:space:]]*FROM[[:space:]]' -- || true; } |
    while IFS= read -r f; do
      case "$f" in *.md) continue ;; esac
      awk '/^[[:space:]]*(#|$)/ { next }
           /^[[:space:]]*ARG[[:space:]]/ { next }
           { found = ($0 ~ /^[[:space:]]*FROM[[:space:]]/); exit }
           END { exit !found }' "$f" && printf '%s\n' "$f"
    done
}

unlisted() {
  LC_ALL=C comm -13 <(listed | LC_ALL=C sort) <(by_content | LC_ALL=C sort)
}

# What the workflow at $1 is missing: one line each, nothing when it is whole.
# Comment lines do not count: a path or a call named only in a comment does nothing.
workflow_problems() {
  local glob code
  code=$(grep -vE '^[[:space:]]*#' "$1")
  for glob in "'**/Dockerfile'" "'**/Dockerfile.*'" "'**/*.Dockerfile'"; do
    grep -qF -- "- $glob" <<< "$code" ||
      echo "check-dockerfiles-linted: the pull_request paths of $1 miss $glob"
  done
  grep -qF '<(ops/ci/check-dockerfiles-linted.sh --list)' <<< "$code" ||
    echo "check-dockerfiles-linted: $1 does not lint the files ops/ci/check-dockerfiles-linted.sh --list names"
}

self_test() {
  local t
  t=$(mktemp -d)
  # shellcheck disable=SC2064  # t is local: expand it now
  trap "rm -rf '$t'" EXIT
  (
    cd "$t"
    git init -q .
    mkdir -p a c
    printf 'FROM scratch\n' > Dockerfile
    # shellcheck disable=SC2016  # ${BASE} is Dockerfile text
    printf '# syntax=docker/dockerfile:1\nARG BASE=scratch\nFROM ${BASE}\n' > a/tool.Dockerfile
    # shellcheck disable=SC2016
    printf 'ARG BASE=scratch\n\nFROM ${BASE}\n' > c/Containerfile
    printf '# Title\nFROM here on, a paragraph.\n' > README.md
    printf 'SELECT id\nFROM t;\n' > q.sql
    printf '"""Doc."""\nfrom os import path\n' > m.py
    git add -A
    got=$(unlisted)
    [ "$got" = c/Containerfile ] || { echo "self-test: expected c/Containerfile refused, got: ${got:-nothing}" >&2; exit 1; }
    git mv c/Containerfile c/Dockerfile.tool
    got=$(unlisted)
    [ -z "$got" ] || { echo "self-test: expected nothing refused after the rename, got: $got" >&2; exit 1; }
    # A workflow that names the paths and the --list call only in comments lints nothing.
    printf '%s\n' "# paths: - '**/Dockerfile' - '**/Dockerfile.*' - '**/*.Dockerfile'" \
      "# files < <(ops/ci/check-dockerfiles-linted.sh --list)" \
      'on:' '  pull_request:' '    paths:' "      # - '**/Dockerfile'" \
      "      # - '**/Dockerfile.*'" "      # - '**/*.Dockerfile'" \
      'jobs:' '  lint:' '    steps:' '      - run: echo nothing linted' > commented.yml
    got=$(workflow_problems commented.yml | wc -l | tr -d ' ')
    [ "$got" = 4 ] || { echo "self-test: expected 4 problems in a workflow that names everything only in comments, got $got" >&2; exit 1; }
    got=$(workflow_problems "$OLDPWD/$WORKFLOW")
    [ -z "$got" ] || { echo "self-test: expected $WORKFLOW whole, got: $got" >&2; exit 1; }
  )
  echo "check-dockerfiles-linted --self-test: ok"
}

case "${1:-}" in
  --list) listed; exit 0 ;;
  --self-test) self_test; exit 0 ;;
  "") ;;
  *) echo "usage: $0 [--list|--self-test]" >&2; exit 2 ;;
esac

bad=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  echo "check-dockerfiles-linted: $f starts with FROM but $WORKFLOW does not lint it: name it Dockerfile, Dockerfile.<name> or <name>.Dockerfile" >&2
  bad=1
done <<< "$(unlisted)"
problems=$(workflow_problems "$WORKFLOW")
[ -z "$problems" ] || { printf '%s\n' "$problems" >&2; bad=1; }
[ "$bad" = 0 ] && echo "check-dockerfiles-linted: $(listed | wc -l | tr -d ' ') Dockerfiles, all linted by $WORKFLOW"
exit "$bad"

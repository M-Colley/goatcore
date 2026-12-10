#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# bootstrap.sh — create the mirror repository's main, once.
#
#   GH_TOKEN=<an org admin's token> ops/postgres/change-journal/mirror/bootstrap.sh [--dispatch] [OWNER/REPO]
#
# Run by a person with org admin, from a goatcore checkout, against an EMPTY
# repository (default USAREUR-AF/pg-change-journal). It refuses a repository
# that already has a branch.
#
# Why these steps. main must end up holding two files, README.md and
# .github/workflows/mirror-from-goatcore.yml (the first sync then brings the
# component's tree through a pull request), in commits GitHub signs. The
# organisation's rules on a default branch admit only its creation without a
# pull request, and the contents API writes one file per commit. So:
#   1. the contents API writes README.md to a branch `bootstrap`, which in an
#      empty repository becomes the default branch (a commit GitHub signs);
#   2. main is created at that commit (main is not the default branch yet, so no
#      rule applies to it);
#   3. createCommitOnBranch adds the workflow to main (a commit GitHub signs);
#   4. main becomes the default branch and `bootstrap` is deleted.
# Then Actions is enabled. The workflow runs once the GitHub App
# goat-change-journal-mirror is installed on the repository and its ID and key
# are set (the variable MIRROR_APP_ID and the secret MIRROR_APP_PRIVATE_KEY, by
# a person; this script sets neither). With --dispatch the workflow is run once.
set -euo pipefail

DISPATCH=0
if [ "${1:-}" = "--dispatch" ]; then DISPATCH=1; shift; fi
REPO="${1:-USAREUR-AF/pg-change-journal}"
HERE="$(cd "$(dirname "$0")" && pwd)"
README="$HERE/README.md"
WORKFLOW="$HERE/../.github/workflows/mirror-from-goatcore.yml"
WF_PATH=".github/workflows/mirror-from-goatcore.yml"

die() { echo "bootstrap: $*" >&2; exit 1; }
command -v gh >/dev/null || die "needs the gh CLI"
[ -n "${GH_TOKEN:-}" ] || die "set GH_TOKEN to an org admin's token"
[ -f "$README" ] && [ -f "$WORKFLOW" ] || die "run from a goatcore checkout ($README, $WORKFLOW)"

branches=$(gh api "repos/$REPO/branches" --jq 'length')
[ "$branches" = "0" ] || die "$REPO already has $branches branch(es); bootstrap is for an empty repository"

b64() { base64 < "$1" | tr -d '\n'; }

echo "1/5 README.md on branch bootstrap"
seed=$(gh api -X PUT "repos/$REPO/contents/README.md" \
  -f message="Mirror of goatcore ops/postgres/change-journal: README" \
  -f content="$(b64 "$README")" -f branch=bootstrap --jq .commit.sha)
echo "    $seed"

echo "2/5 main at $seed"
gh api -X POST "repos/$REPO/git/refs" -f ref=refs/heads/main -f sha="$seed" --jq .ref >/dev/null

echo "3/5 the workflow on main (createCommitOnBranch)"
oid=$(python3 - "$REPO" "$seed" "$WF_PATH" "$(b64 "$WORKFLOW")" <<'PY' | gh api graphql --input - --jq .data.createCommitOnBranch.commit.oid
import json, sys
repo, head, path, contents = sys.argv[1:5]
print(json.dumps({
    "query": "mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }",
    "variables": {"input": {
        "branch": {"repositoryNameWithOwner": repo, "branchName": "main"},
        "expectedHeadOid": head,
        "message": {"headline": "Mirror of goatcore ops/postgres/change-journal: the workflow that keeps goatcore-history current"},
        "fileChanges": {"additions": [{"path": path, "contents": contents}]},
    }},
}))
PY
)
[ -n "$oid" ] || die "createCommitOnBranch returned no commit"
echo "    $oid"

echo "4/5 main becomes the default branch; bootstrap is deleted"
gh api -X PATCH "repos/$REPO" -f default_branch=main --jq .default_branch >/dev/null
gh api -X DELETE "repos/$REPO/git/refs/heads/bootstrap"

echo "5/5 Actions enabled"
# Only GitHub-owned actions and the pinned token action may run here.
gh api -X PUT "repos/$REPO/actions/permissions" -F enabled=true -f allowed_actions=selected >/dev/null
gh api -X PUT "repos/$REPO/actions/permissions/selected-actions" -F github_owned_allowed=true -F verified_allowed=false \
  -f "patterns_allowed[]=actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc" >/dev/null
if [ "$DISPATCH" = 1 ]; then
  gh api -X POST "repos/$REPO/actions/workflows/mirror-from-goatcore.yml/dispatches" -f ref=main
  echo "    the workflow dispatched once"
fi

for sha in "$seed" "$oid"; do
  v=$(gh api "repos/$REPO/commits/$sha" --jq .commit.verification.verified)
  echo "commit $sha verified=$v"
done
echo "bootstrap: done; watch: gh run list --repo $REPO --workflow mirror-from-goatcore.yml"

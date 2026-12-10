#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# fresh-source.sh — contract clause C3 (fresh source) on a real run: refuse to
# touch a host from a checkout that is behind the source of record in what a
# deploy reads.
#
# docs/design/goatbuilder-conformance.md §C3: the declaration read is the
# current one on origin; a stale checkout is refused with the command to fix it.
# A deploy reads ops/ansible (roles, plays, group_vars, inventory, the rendered
# pins.yml) and ops/pins. Ansible renders whole files, so a role or group_vars
# file rendered from a tree missing a merged change silently removes what that
# change added on the host, and the play reports success.
#
# One check, both avenues (ADR 1201): ansible-preflight.sh runs it before every
# play; deploy-component.sh, rollback.sh, goat-standup.sh and the goatbuilder
# binary run it once before the first host is touched and pin the trunk commit
# it read (GOAT_FRESH_SOURCE_TRUNK), so every later play in the same run is
# judged against the same commit and a merge landing mid-run cannot stop a run
# half way.
#
#   behind <remote>/main in ops/ansible or ops/pins  -> REFUSE (GB-064), exit 1
#   ahead of it (this branch's own commits)          -> WARN, naming them, exit 0
#   current                                          -> exit 0
#   <remote> cannot be fetched                       -> REFUSE (GB-065), exit 1,
#                                                       unless --offline
#
# usage: fresh-source.sh [--repo DIR] [--remote NAME] [--offline] [--quiet] [--release-tag TAG [--release-only]]
#   --offline   an islanded site: do not fetch; judge against the cached
#               <remote>/main and say so. Also GOAT_DEPLOY_OFFLINE=1, which the
#               rollback-ledger role records in the row it writes.
#   --quiet     print nothing on success (the per-play call under a pinned trunk)
# Prints the trunk commit it judged against on stdout (empty when there is none).
#
# A release checkout: when --release-tag names a tag (goatbuilder passes
# goatbuilder/v<its own version>; no environment variable can, so the script
# avenue and the plays a run starts stay judged against main) and HEAD is at or
# on top of that tag's commit, the checkout is the release that binary is, and it
# is judged against the tag in place of <remote>/main. On top: the tag's commit
# is an ancestor of HEAD and none of the commits between them is on the cached
# <remote>/main, so they are the operator's own (a site's group_vars, say); they
# are named in a warning unless --quiet. A checkout that reached past the tag
# along main is judged against main as below. At or on top of the tag, what a
# deploy reads from upstream (ops/ansible and ops/pins outside SITE_CONFIG, the
# site's own files) must be byte-identical to the tag in the working tree,
# committed or not, untracked files included: a file that differs is refused
# (GB-064), naming it, with the fix of putting it back as the tag has it. Online, the tag on <remote> must be
# that commit. Offline, the local tag must be an annotated tag at that commit,
# on the cached <remote>/main when one exists, and that commit's
# crates/goatbuilder/Cargo.toml must carry the version the tag names. The tag's
# commit is what it prints, so a pinned trunk judges HEAD..tag, which is empty.
# Any other checkout is judged as below, and a refusal names both.
# --release-only asks only that question: a checkout that is not at or on top
# of the tag exits 3 instead of being judged against main (ansible-preflight.sh
# asks it for a checkout on main whose trunk commit is a release tag's).
#
# The trunk remote: --remote, else $GOAT_ANSIBLE_TRUNK_REMOTE, else the remote
# whose URL is the source repository the checkout declares (repo.source in
# ops/goatbuilder/goatbuilder.yaml, read by project-setting.sh), else `origin` —
# the same order as ansible-preflight.sh. The trunk branch is main, or
# $GOAT_ANSIBLE_TRUNK_BRANCH for a fork whose deploy trunk is another branch;
# <remote>/main above then reads <remote>/<that branch>.
#
# An assembled tree (a `.goat-assembled` marker at the root: goatcore at the
# commit in goatcore.ref, optional public layers goatstuff and goatrodeo at the
# commits in goatstuff.ref and goatrodeo.ref, and an environment overlay copied
# over it) is judged against those commits instead — goatcore.ref, each layer's
# ref and the overlay's main; see
# ops/scripts/lib/source_of_record.py. --remote does not apply to it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
REMOTE=""; OFFLINE="${GOAT_DEPLOY_OFFLINE:-0}"; QUIET=0; TAG=""; RELEASE_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --repo|--remote|--release-tag)
      [ $# -ge 2 ] || { echo "fresh-source: $1 needs a value" >&2; exit 2; } ;;
  esac
  case "$1" in
    --repo) REPO="$2"; shift 2 ;;
    --remote) REMOTE="$2"; shift 2 ;;
    --offline) OFFLINE=1; shift ;;
    --quiet) QUIET=1; shift ;;
    # goatbuilder passes --release-tag only to a script with this arm as
    # written (a line starting "--release-tag)"): keep its form.
    --release-tag) TAG="$2"; shift 2 ;;
    --release-only) RELEASE_ONLY=1; shift ;;
    -h|--help) sed -n '2,67p' "$0"; exit 0 ;;
    *) echo "fresh-source: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ "$OFFLINE" = 1 ] || OFFLINE=0
[ "$RELEASE_ONLY" = 0 ] || [ -n "$TAG" ] || { echo "fresh-source: --release-only needs --release-tag" >&2; exit 2; }
PATHS=(ops/ansible ops/pins)
# The site's own config under PATHS: what a goatlite and its federation write or
# tell the reader to edit. On a release checkout these may differ from the tag;
# every other file under PATHS must be the tag's. One list, read only here.
SITE_CONFIG=(
  # Every group's own directory: goatlite-render.py writes <name>_hosts/vars.yml,
  # spire.yml, grant-keyd.yml, minio.yml, audit-subscriber.yml; generate-pins.py
  # <name>_hosts/pins.yml; standup-mesh-record.py (phase 8) the mesh addresses in
  # <site>_hosts/ and <site>_obs_hosts/; `federate allocate` <group>/peering-values.yml,
  # peering-deployment.yml, peerings.yml, switches.yml; the federation page has the
  # reader edit <name>_hosts/spire.yml, <edge_group>/, peering_edges/ and all/.
  # The tag's only directory here is _examples/, which no inventory group reads.
  ':(exclude,glob)ops/ansible/group_vars/*/**'
  # The federation page, the call: the WireGuard FIPS statement goes in all.yml.
  ':(exclude)ops/ansible/group_vars/all.yml'
  # goatlite-render.py: a marker block per goatnet.
  ':(exclude)ops/ansible/group_vars/.groupvars-parity.yaml'
  ':(exclude)ops/ansible/inventory/mgmt-hosts.ini'
  ':(exclude)ops/ansible/inventory/doors.yaml'
  ':(exclude)ops/ansible/inventory/relay-tls-posture.sh'
  ':(exclude)ops/ansible/netbird_acl_taxonomy.yml'
  ':(exclude)ops/pins/lite-pins.yaml'
  # goatlite-render.py regenerates it from the rule intents.
  ':(exclude)ops/ansible/netbird_acl_matrix.yml'
  # generate-door-inventory.py, which goatlite-render.py and goat-standup.sh run.
  ':(exclude)ops/ansible/inventory/doors.ini'
  ':(exclude)ops/ansible/inventory/doors-groupvars.ini'
  # standup-mesh-record.py (phase 8): each host's mesh address.
  ':(exclude)ops/ansible/inventory/mgmt-hosts-mesh.ini'
  # A grown goatlite's relays (goatlite-render.py: generated in phase 7 from terraform-<name>/).
  ':(exclude,glob)ops/ansible/inventory/hosts-*.ini'
  # `federate allocate`: peering-edges.ini, or peering-<edge_group>.ini.
  ':(exclude,glob)ops/ansible/inventory/peering-*.ini'
)
# A file the site edits in part: tutorial 01 has the reader add the goatnet's
# row under `goatnets:` in ops/pins/fleet-pins.yaml and its `deviations:` under
# each component; every other key (the components' images) must be the tag's.
# Compared as YAML (PyYAML, which goatlite-render.py and gen-config.py need too);
# without PyYAML the file is compared byte for byte.
SITE_CONFIG_IN_PART=(ops/pins/fleet-pins.yaml)
in_part_same() { # <file>: the tag's and the working tree's agree outside the site's keys
  git -C "$REPO" show "$TAG_SHA:$1" 2>/dev/null | python3 -c '
import sys
try:
    import yaml
except ImportError:
    sys.exit(1)
def upstream(d):
    d = dict(d or {})
    d.pop("goatnets", None)
    d["components"] = {k: {kk: vv for kk, vv in (v or {}).items() if kk != "deviations"} if isinstance(v, dict) else v
                       for k, v in (d.get("components") or {}).items()}
    return d
try:
    tag = yaml.safe_load(sys.stdin)
    with open(sys.argv[1]) as f:
        now = yaml.safe_load(f)
except Exception:
    sys.exit(1)
sys.exit(0 if isinstance(tag, dict) and isinstance(now, dict) and upstream(tag) == upstream(now) else 1)
' "$REPO/$1" 2>/dev/null
}

# --- an assembled tree: goatcore at goatcore.ref with an overlay copied over it ---
# Its source of record is the pair (goatcore commit, overlay commit), not a trunk
# remote of this checkout: the tree's HEAD must be the goatcore.ref commit, the
# files it deploys from must be the overlay commit's, and that overlay commit must
# not be behind the overlay's main. Same codes, same stdout contract (the commit
# the drivers pin in GOAT_FRESH_SOURCE_TRUNK). ops/scripts/lib/source_of_record.py.
if [ -f "$REPO/.goat-assembled" ]; then
  SOR_ARGS=(check --repo "$REPO")
  [ "$OFFLINE" = 1 ] && SOR_ARGS+=(--offline)
  [ "$QUIET" = 1 ] && SOR_ARGS+=(--quiet)
  exec python3 "$HERE/lib/source_of_record.py" "${SOR_ARGS[@]}"
fi

if [ -z "$REMOTE" ]; then
  if [ -n "${GOAT_ANSIBLE_TRUNK_REMOTE:-}" ]; then REMOTE="$GOAT_ANSIBLE_TRUNK_REMOTE"
  else
    REMOTE="$("$HERE/project-setting.sh" --repo "$REPO" trunk-remote 2>/dev/null || true)"
    [ -n "$REMOTE" ] || REMOTE=origin
  fi
fi
BRANCH="${GOAT_ANSIBLE_TRUNK_BRANCH:-main}"
TRUNK="$REMOTE/$BRANCH"

branch="$(git -C "$REPO" symbolic-ref --quiet --short HEAD 2>/dev/null || echo "")"
if [ "$branch" = main ] || [ "$branch" = master ] || [ "$branch" = "$BRANCH" ]; then
  FIX="GOAT_ALLOW_MASTER_GIT_MUTATE=1 git -C $REPO pull --ff-only $REMOTE $BRANCH"
else
  FIX="git -C $REPO fetch $REMOTE $BRANCH && git -C $REPO rebase $TRUNK"
fi

# --- a release checkout: HEAD at or on top of the binary's own release tag ------
RULE=""; UNCHECKED=""
if [ -n "$TAG" ]; then
  RULE_HEAD="  A run goes from a checkout at or on top of $TAG (the release of this goatbuilder), with only its own commits on top, or from one current with $TRUNK"
  RULE="$RULE_HEAD; HEAD $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo '?') is neither."
  UNCHECKED="$RULE_HEAD; $REMOTE did not answer, so whether HEAD is on $TAG could not be checked either."
fi
if [ -n "$TAG" ] && [ -z "${GOAT_FRESH_SOURCE_TRUNK:-}" ]; then
  HEAD_SHA="$(git -C "$REPO" rev-parse --verify --quiet 'HEAD^{commit}' 2>/dev/null || echo "")"
  TAG_SHA=""
  if [ "$OFFLINE" = 1 ]; then
    # Only the release: an annotated tag (a release tag is one) whose commit is on
    # the cached trunk, when there is one. A local tag of that name elsewhere is
    # judged as any other HEAD.
    if [ "$(git -C "$REPO" cat-file -t "refs/tags/$TAG" 2>/dev/null || echo "")" = tag ]; then
      TAG_SHA="$(git -C "$REPO" rev-parse --verify --quiet "refs/tags/$TAG^{commit}" 2>/dev/null || echo "")"
      CACHED="$(git -C "$REPO" rev-parse --verify --quiet "$TRUNK^{commit}" 2>/dev/null || echo "")"
      if [ -n "$TAG_SHA" ] && [ -n "$CACHED" ] && ! git -C "$REPO" merge-base --is-ancestor "$TAG_SHA" "$CACHED" 2>/dev/null; then
        TAG_SHA=""
      fi
      # The release commit carries the release's version: the version in the
      # tag's name must be the package version at that commit, which a tag
      # made by hand on an older commit is not.
      if [ -n "$TAG_SHA" ]; then
        AT="$(git -C "$REPO" show "$TAG_SHA:crates/goatbuilder/Cargo.toml" 2>/dev/null \
          | awk '/^\[/ { p = ($0 == "[package]") } p && /^version[ \t]*=/ { gsub(/^version[ \t]*=[ \t]*"|".*$/, ""); print; exit }' || echo "")"
        [ "$AT" = "${TAG##*/v}" ] || TAG_SHA=""
      fi
    fi
  else
    # The tag on the remote, peeled to its commit (an annotated tag lists both lines).
    TAG_SHA="$(GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -o BatchMode=yes -o ConnectTimeout=10}" \
      git -C "$REPO" ls-remote "$REMOTE" "refs/tags/$TAG" "refs/tags/$TAG^{}" 2>/dev/null \
      | awk -v t="refs/tags/$TAG" '{ c[$2] = $1 } END { if ((t "^{}") in c) print c[t "^{}"]; else print c[t] }' || echo "")"
  fi
  # On top: the tag's commit is an ancestor of HEAD, and no commit between them
  # is on the cached trunk (the operator's own commits, not main's).
  ON_TOP=""
  if [ -n "$HEAD_SHA" ] && [ -n "$TAG_SHA" ] && [ "$HEAD_SHA" != "$TAG_SHA" ] \
     && git -C "$REPO" merge-base --is-ancestor "$TAG_SHA" "$HEAD_SHA" 2>/dev/null; then
    ALL="$(git -C "$REPO" rev-list --count "$TAG_SHA..$HEAD_SHA" 2>/dev/null || echo 0)"
    OWN="$ALL"
    CACHED_TRUNK="$(git -C "$REPO" rev-parse --verify --quiet "$TRUNK^{commit}" 2>/dev/null || echo "")"
    if [ -n "$CACHED_TRUNK" ]; then
      OWN="$(git -C "$REPO" rev-list --count "$TAG_SHA..$HEAD_SHA" "^$CACHED_TRUNK" 2>/dev/null || echo -1)"
    fi
    if [ "$ALL" -gt 0 ] && [ "$OWN" = "$ALL" ]; then
      ON_TOP="$(git -C "$REPO" log --format='%h %s' "$TAG_SHA..$HEAD_SHA" 2>/dev/null || true)"
    fi
  fi
  if [ -n "$HEAD_SHA" ] && { [ "$HEAD_SHA" = "$TAG_SHA" ] || [ -n "$ON_TOP" ]; }; then
    # What a deploy reads from upstream is the tag's, byte for byte: the working
    # tree against the tag's commit (committed and uncommitted edits alike) and
    # untracked files, outside the site's own config.
    LIST=""
    CHANGED="$(git -C "$REPO" diff --name-only "$TAG_SHA" -- "${PATHS[@]}" "${SITE_CONFIG[@]}" 2>/dev/null || true)"
    UNTRACKED="$(git -C "$REPO" ls-files --others --exclude-standard -- "${PATHS[@]}" "${SITE_CONFIG[@]}" 2>/dev/null || true)"
    if [ -n "$CHANGED$UNTRACKED" ]; then
      BACK=""; GONE=""; PART=""; KEEP=""
      while IFS= read -r f; do
        [ -n "$f" ] || continue
        for p in "${SITE_CONFIG_IN_PART[@]}"; do
          if [ "$f" = "$p" ]; then
            if [ -f "$REPO/$f" ] && in_part_same "$f"; then continue 2; fi
            KEEP="$KEEP$f
"
            PART="$PART $f"
            continue 2
          fi
        done
        KEEP="$KEEP$f
"
        if git -C "$REPO" cat-file -e "$TAG_SHA:$f" 2>/dev/null; then BACK="$BACK $f"; else GONE="$GONE $f"; fi
      done <<EOF_CHANGED
$CHANGED
$UNTRACKED
EOF_CHANGED
      LIST="$(printf '%s' "$KEEP" | grep -v '^$' || true)"
    fi
    if [ -n "$LIST" ]; then
      N="$(printf '%s\n' "$LIST" | grep -c .)"
      BACK_FIX=""
      [ -z "$BACK" ] || BACK_FIX="git -C $REPO checkout $TAG --$BACK"
      [ -z "$GONE" ] || BACK_FIX="${BACK_FIX:+$BACK_FIX, and }remove what $TAG does not have:$GONE"
      # A file the site edits in part keeps the site's keys: put back the rest.
      [ -z "$PART" ] || BACK_FIX="${BACK_FIX:+$BACK_FIX, and }in$PART keep only the goatnets: rows and each component's deviations: as changes, the rest as $TAG has it (git -C $REPO diff $TAG --$PART)"
      {
        echo "fresh-source: GB-064 REFUSE — this checkout is at or on top of the release tag $TAG, but $N file(s) a deploy reads from upstream (${PATHS[*]}, outside the site's own config) differ from the release tag; refusing before any host is touched (contract C3)."
        printf '%s\n' "$LIST" | sed -n '1,10s/^/    /p'
        if [ "$N" -gt 10 ]; then echo "    … and $((N - 10)) more"; fi
        echo "  This goatbuilder deploys the roles, plays and pins of $TAG; a site changes only its own config (group_vars, its inventory, its pins), committed or not."
        echo "  fix: $BACK_FIX"
      } >&2
      exit 1
    fi
    if [ "$QUIET" = 0 ]; then
      if [ -n "$ON_TOP" ]; then WHERE="on top of the release tag $TAG"; else WHERE="the release tag $TAG"; fi
      if [ "$OFFLINE" = 1 ]; then
        echo "fresh-source: OFFLINE — HEAD is $WHERE (the local tag; $REMOTE not asked), the release of this goatbuilder; judged against the tag, not $TRUNK. The run is recorded as offline." >&2
      else
        echo "fresh-source: HEAD is $WHERE on $REMOTE, the release of this goatbuilder; judged against the tag, not $TRUNK." >&2
      fi
      if [ -n "$ON_TOP" ]; then
        N="$(printf '%s\n' "$ON_TOP" | grep -c .)"
        echo "fresh-source: WARN — this checkout carries $N commit(s) of its own on top of $TAG; they are deployed with this run:" >&2
        printf '%s\n' "$ON_TOP" | sed -n '1,5s/^/    /p' >&2
        if [ "$N" -gt 5 ]; then echo "    … and $((N - 5)) more" >&2; fi
      fi
    fi
    echo "$TAG_SHA"
    exit 0
  fi
fi
# Not at or on top of the tag (or the trunk is pinned): only the release was asked.
[ "$RELEASE_ONLY" = 0 ] || exit 3

# --- the trunk commit to judge against ------------------------------------------
SHA=""
if [ -n "${GOAT_FRESH_SOURCE_TRUNK:-}" ]; then
  # Pinned by the driver that ran this check before the first host: no fetch.
  SHA="$(git -C "$REPO" rev-parse --verify --quiet "${GOAT_FRESH_SOURCE_TRUNK}^{commit}" 2>/dev/null || echo "")"
  [ -n "$SHA" ] || { echo "fresh-source: GOAT_FRESH_SOURCE_TRUNK=$GOAT_FRESH_SOURCE_TRUNK is not a commit in $REPO" >&2; exit 2; }
elif [ "$OFFLINE" = 1 ]; then
  SHA="$(git -C "$REPO" rev-parse --verify --quiet "$TRUNK^{commit}" 2>/dev/null || echo "")"
  if [ -z "$SHA" ]; then
    echo "fresh-source: OFFLINE — no cached $TRUNK in this checkout, so there is nothing to judge it against; proceeding as an offline run." >&2
    exit 0
  fi
  echo "fresh-source: OFFLINE — not fetching $REMOTE; judging this checkout against the cached $TRUNK at $(git -C "$REPO" rev-parse --short "$SHA") ($(git -C "$REPO" log -1 --format=%cr "$SHA")). The run is recorded as offline." >&2
else
  # BatchMode and a connect timeout: an unreachable remote is an answer, not a hang.
  if ! GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -o BatchMode=yes -o ConnectTimeout=10}" \
       git -C "$REPO" fetch --quiet "$REMOTE" "$BRANCH" 2>/dev/null; then
    {
      echo "fresh-source: GB-065 REFUSE — could not fetch $REMOTE $BRANCH, so this checkout cannot be shown current with the source of record (contract C3); refusing before any host is touched."
      echo "  fix: restore the connection to $REMOTE and re-run."
      echo "  On an islanded site, re-run with --offline: the run is then judged against the cached $TRUNK and recorded as offline."
      [ -z "$UNCHECKED" ] || echo "$UNCHECKED"
    } >&2
    exit 1
  fi
  SHA="$(git -C "$REPO" rev-parse --verify --quiet "$TRUNK^{commit}" 2>/dev/null || echo "")"
  if [ -z "$SHA" ]; then
    echo "fresh-source: GB-065 REFUSE — fetched $REMOTE, but it has no $BRANCH branch to judge against." >&2
    [ -z "$RULE" ] || echo "$RULE" >&2
    exit 1
  fi
fi

# --- behind: the trunk carries changes to what a deploy reads that HEAD lacks -----
MISSING="$(git -C "$REPO" log --format='%h %s' "HEAD..$SHA" -- "${PATHS[@]}" 2>/dev/null || true)"
if [ -n "$MISSING" ]; then
  N="$(printf '%s\n' "$MISSING" | grep -c .)"
  {
    echo "fresh-source: GB-064 REFUSE — this checkout is behind $TRUNK in what a deploy reads (${PATHS[*]}); refusing before any host is touched (contract C3)."
    echo "  HEAD $(git -C "$REPO" rev-parse --short HEAD) (${branch:-detached HEAD}); $TRUNK $(git -C "$REPO" rev-parse --short "$SHA")"
    echo "  $N commit(s) on $TRUNK not in this checkout change those paths (newest first):"
    # sed reads the whole list: head would close the pipe early, and printf
    # would end the script on SIGPIPE (pipefail) before the count and the fix.
    printf '%s\n' "$MISSING" | sed -n '1,10s/^/    /p'
    if [ "$N" -gt 10 ]; then echo "    … and $((N - 10)) more"; fi
    echo "  A role, play or group_vars file rendered from this tree would remove on the host what those commits added, and the play would report success."
    [ -z "$RULE" ] || echo "$RULE"
    echo "  fix: $FIX"
  } >&2
  exit 1
fi

# --- ahead: this branch's own commits go out with the run -------------------------
if [ "$QUIET" = 0 ]; then
  AHEAD="$(git -C "$REPO" log --format='%h %s' "$SHA..HEAD" 2>/dev/null || true)"
  if [ -n "$AHEAD" ]; then
    N="$(printf '%s\n' "$AHEAD" | grep -c .)"
    {
      echo "fresh-source: WARN — this checkout carries $N commit(s) not on $TRUNK; they are deployed with this run:"
      printf '%s\n' "$AHEAD" | sed -n '1,5s/^/    /p'
      if [ "$N" -gt 5 ]; then echo "    … and $((N - 5)) more"; fi
    } >&2
  fi
fi
echo "$SHA"

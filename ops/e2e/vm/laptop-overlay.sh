#!/usr/bin/env bash
# laptop-overlay.sh: the VM founder run's private overlay (gate J26;
# docs/design/goatbuilder-build-targets.md section 3.10), as a goatnet's owner
# keeps one. Runs ON the laptop, from the checkout (founder.sh --then overlay).
#
#   laptop-overlay.sh source
#       A synthetic repository (~/overlay-source) holds the type's play and role.
#       Two SSH keys are made for the run (~/overlay-keys): `release`, whose
#       public key the type file names as its signer, and `other`. The play's
#       commit is tagged rel/v1, signed by `release`, and by-other, signed by
#       `other`. The type file, pinned by rel/v1 and its signer, waits in
#       ~/overlay-staged until public-plans puts it in place. It declares the NetBird
#       group EXAMPLE-OVERLAY, a group of the site's own taxonomy (ADR 1275 row 2e),
#       which founder.sh adds to the goatnet's ACL with a one-way SSH rule from
#       PLATFORM-ADMIN before the first join.
#   laptop-overlay.sh public-plans <goatnet> <site>
#       Every public type's join-node plan at <site>, and the standup plan, before
#       and after the overlay's type file is put in place: the same bytes and the
#       same exit. The types the run knows are the public ones and example-overlay.
#   laptop-overlay.sh refused <case> <goatnet> <site> <node> <address>
#       The type file pinned another way: join-node is refused with the case's
#       code and words before any phase. Then the type file is put back.
#       unreachable  a repository that is not there         GB-420 (check: fetch)
#       missing      a tag the repository does not have     GB-420 (check: fetch)
#       unpinned     a tag with no signer, which can move   GB-374
#       wrong-signer a tag that another key signed          GB-420 (check: signer)
#   laptop-overlay.sh read-back <address>
#       The file the type's play wrote on the machine, as the play wrote it.
#   laptop-overlay.sh changed-copy <goatnet> <site> <node> <address>
#       The kept copy of the play, changed after it was fetched: phase 13 is refused
#       before its play (GB-420). Then the line is taken out again.
set -euo pipefail
SRC="$HOME/overlay-source"; KEYS="$HOME/overlay-keys"; STAGED="$HOME/overlay-staged/example-overlay.yaml"
TYPE_FILE="ops/goatbuilder/overlay/targets/example-overlay.yaml"
signer() { cut -d' ' -f1,2 "$KEYS/$1.pub"; }
git_src() { git -C "$SRC" -c user.name="vm founder" -c user.email=vm@example.org -c gpg.format=ssh "$@"; }
# type_file <repository> <tag> [signer]
type_file() {
  printf 'schema: goatbuilder-target/v1\ntype: example-overlay\nfamilies: [host-class]\nmesh_groups: [EXAMPLE-OVERLAY]\nsource:\n  repository: %s\n  tag: %s\n' "$1" "$2"
  [ -z "${3:-}" ] || printf '  signer: %s\n' "$3"
  printf 'phases:\n  - label: the example overlay role\n    plays:\n      - {play: deploy/example-overlay.yml, args: "-e target={group}", from: source}\n'
}
# join <goatnet> <site> <node> <address> <phase>: one join-node phase, as founder.sh runs one.
join() { env OWNER_EMAIL=admin@example.org goatbuilder --offline --yes join-node "$1" --site "$2" --node "$3" --class example-overlay --address "$4" --from "$5" --to "$5"; }
# expect <code> <words> <command...>: the command fails and says both; with PHASES=none
# (the default) it also ran no phase.
expect() {
  local code="$1" words="$2" out rc=0; shift 2
  out=$("$@" 2>&1) || rc=$?
  printf '%s\n' "$out"
  [ "$rc" != 0 ] || { echo "laptop-overlay: expected a refusal ($code), and the run passed" >&2; return 1; }
  case "$out" in *"$code"*) ;; *) echo "laptop-overlay: no $code in the refusal" >&2; return 1 ;; esac
  case "$out" in *"$words"*) ;; *) echo "laptop-overlay: the refusal does not say: $words" >&2; return 1 ;; esac
  if [ "${PHASES:-none}" = none ]; then
    case "$out" in *"=== Phase"*) echo "laptop-overlay: a phase ran before the refusal" >&2; return 1 ;; esac
  fi
  echo "refused as expected: $code, $words"
}

case "${1:-}" in
  source)
    mkdir -p "$SRC/deploy" "$SRC/roles/example-overlay-marker/tasks" "$KEYS" "$(dirname "$STAGED")"
    cat > "$SRC/deploy/example-overlay.yml" <<'Y'
- name: the example overlay role
  hosts: "{{ target | mandatory }}"
  become: true
  roles: [example-overlay-marker]
Y
    cat > "$SRC/roles/example-overlay-marker/tasks/main.yml" <<'Y'
- name: the file the run reads back
  ansible.builtin.copy:
    dest: /etc/goat-example-overlay
    content: "built by the example overlay type\n"
    mode: "0644"
Y
    git -C "$SRC" init -q
    git_src add -A
    git_src -c commit.gpgsign=false commit -q -m "a synthetic overlay's play"
    for k in release other; do ssh-keygen -q -t ed25519 -N "" -C "" -f "$KEYS/$k"; done
    git_src -c user.signingkey="$KEYS/release" tag -s rel/v1 -m "the overlay's first release"
    git_src -c user.signingkey="$KEYS/other" tag -s by-other -m "signed by another key"
    type_file "file://$SRC" rel/v1 "$(signer release)" > "$STAGED"
    echo "commit $(git -C "$SRC" rev-parse HEAD), tag rel/v1 signed by the run's release key"
    ;;
  public-plans)
    NET="$2"; SITE="$3"; B="$HOME/overlay-plans/before"; A="$HOME/overlay-plans/after"
    [ ! -e "$TYPE_FILE" ] || { echo "laptop-overlay: $TYPE_FILE is already in place" >&2; exit 1; }
    public=$(cd ops/goatbuilder/targets && for f in *.yaml; do printf '%s\n' "${f%.yaml}"; done)
    render() { # render <dir>: each public type's plan, the standup plan, and the exit of each
      mkdir -p "$1"
      for t in $public; do
        rc=0; goatbuilder --offline -o json --yes join-node "$NET" --site "$SITE" --node plan-1 --class "$t" --dry-run > "$1/$t.json" 2>&1 || rc=$?
        echo "exit $rc" >> "$1/$t.json"
      done
      rc=0; goatbuilder --offline -o json --yes standup "$NET" --dry-run > "$1/standup.json" 2>&1 || rc=$?
      echo "exit $rc" >> "$1/standup.json"
    }
    render "$B"
    mkdir -p "$(dirname "$TYPE_FILE")"; cp "$STAGED" "$TYPE_FILE"
    render "$A"
    diff -r "$B" "$A"
    echo "the same bytes and exits for $(printf '%s\n' "$public" | wc -l | tr -d ' ') public types and standup, with the overlay's type in place"
    # The types this run knows, from the refusal of a type that is none (GB-247). The
    # site declares that class for this one plan, so the refusal is the type's, not the
    # site's (a class the site does not declare is refused first); then the file is put back.
    CFG=ops/goatbuilder/goatbuilder.yaml
    cp "$CFG" "$HOME/overlay-staged/goatbuilder.yaml"
    sed -i "s/^\(      - {name: $SITE, .*classes: {\)/\1no-such-type: {}, /" "$CFG"
    grep -q "^      - {name: $SITE, .*classes: {no-such-type: {}, " "$CFG" || { cp "$HOME/overlay-staged/goatbuilder.yaml" "$CFG"; echo "laptop-overlay: no line for $SITE in $CFG to declare a class on" >&2; exit 1; }
    rc=0; out=$(goatbuilder --offline --yes join-node "$NET" --site "$SITE" --node plan-1 --class no-such-type --dry-run 2>&1) || rc=$?
    cp "$HOME/overlay-staged/goatbuilder.yaml" "$CFG"
    [ "$rc" != 0 ] || { echo "laptop-overlay: a type that is none was not refused" >&2; exit 1; }
    case "$out" in *GB-247*) ;; *) printf '%s\n' "$out" >&2; echo "laptop-overlay: no GB-247 for a type that is none" >&2; exit 1 ;; esac
    known=$(printf '%s\n' "$out" | sed -n 's/.*known: \([^"]*\).*/\1/p' | head -1)
    want=$(printf '%s\nexample-overlay\n' "$public" | LC_ALL=C sort | paste -sd, - | sed 's/,/, /g')
    [ "$known" = "$want" ] || { echo "laptop-overlay: the types known are [$known], not [$want]" >&2; exit 1; }
    echo "types known: $known"
    ;;
  refused)
    CASE="$2"; NET="$3"; SITE="$4"; NODE="$5"; ADDR="$6"
    cp "$TYPE_FILE" "$HOME/overlay-staged/good.yaml"
    case "$CASE" in
      unreachable) type_file "file://$HOME/no-such-repository" rel/v1 "$(signer release)" > "$TYPE_FILE"; code=GB-420; words="(check: fetch)" ;;
      missing) type_file "file://$SRC" rel/v9 "$(signer release)" > "$TYPE_FILE"; code=GB-420; words="no tag rel/v9 fetched" ;;
      unpinned) type_file "file://$SRC" rel/v1 > "$TYPE_FILE"; code=GB-374; words="is pinned only by its signer" ;;
      wrong-signer) type_file "file://$SRC" by-other "$(signer release)" > "$TYPE_FILE"; code=GB-420; words="is not signed by the ssh-ed25519 key" ;;
      *) echo "laptop-overlay: no case $CASE" >&2; exit 2 ;;
    esac
    rc=0; expect "$code" "$words" join "$NET" "$SITE" "$NODE" "$ADDR" 13 || rc=$?
    cp "$HOME/overlay-staged/good.yaml" "$TYPE_FILE"
    exit "$rc"
    ;;
  read-back)
    got=$(ssh -o BatchMode=yes -o ConnectTimeout=10 "ubuntu@$2" cat /etc/goat-example-overlay)
    [ "$got" = "built by the example overlay type" ] || { echo "laptop-overlay: /etc/goat-example-overlay holds [$got]" >&2; exit 1; }
    echo "/etc/goat-example-overlay on $2: $got"
    ;;
  changed-copy)
    NET="$2"; SITE="$3"; NODE="$4"; ADDR="$5"
    play="$HOME/.goat/state/goat-type-sources/example-overlay/$(git -C "$SRC" rev-parse HEAD)/deploy/example-overlay.yml"
    [ -f "$play" ] || { echo "laptop-overlay: no kept copy at $play" >&2; exit 1; }
    cp "$play" "$HOME/overlay-staged/kept-play.yml"
    printf '# changed here\n' >> "$play"
    # Refused inside phase 13, before its play: the phase starts, its play does not run.
    rc=0; PHASES=13 expect GB-420 "is not the commit's content" join "$NET" "$SITE" "$NODE" "$ADDR" 13 || rc=$?
    cp "$HOME/overlay-staged/kept-play.yml" "$play"
    exit "$rc"
    ;;
  *) sed -n '2,31p' "$0" >&2; exit 2 ;;
esac

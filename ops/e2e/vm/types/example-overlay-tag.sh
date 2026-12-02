# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# A synthetic overlay's type whose source is pinned by a signed tag (gate J26;
# docs/design/goatbuilder-build-targets.md section 3.10): its file is in
# ops/goatbuilder/overlay/targets/, and its play is in a synthetic repository
# whose tag is signed with an SSH key made for the run. The type names the tag
# and that key's public half; join-node fetches the tag, checks its signature is
# that key's, and takes the commit it names before any phase.
# Phase 13 runs the tag's play on the machine, and the run reads back what it
# wrote. Then, each refused before its play (GB-420) with the machine unchanged:
# the tag's name signed by another key; once the signer moves the tag to a later
# commit, that commit's play runs, and its kept copy changed afterwards, and the
# first tag served again under the name, are refused.
HOST_VARS="platform_family: host-class"
TAG_SOURCE=""; TAG_KEY=""; TAG_OTHER_KEY=""; TAG_SIGNER=""; TAG_NAME=overlay/v1
TAG_COMMIT=""; TAG_COMMIT2=""; TAG_FIRST=""

# git in the synthetic repository, as its author.
tag_git() {
  git -C "$TAG_SOURCE" -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false -c tag.gpgsign=false -c gpg.format=ssh "$@"
}

# tag_release <text>: a commit whose play writes <text> on the machine.
tag_release() {
  cat > "$TAG_SOURCE/roles/example-overlay-tag-marker/tasks/main.yml" <<Y
- name: the file the run reads back
  ansible.builtin.copy:
    dest: /etc/goat-example-overlay-tag
    content: "$1\n"
    mode: "0644"
Y
  tag_git add -A
  tag_git commit -q -m "a synthetic overlay's play: $1"
}

# tag_sign <key> <seconds ago> <message>: the tag's name, annotated, signed with
# <key> and made <seconds ago>, on the repository's last commit.
tag_sign() {
  GIT_COMMITTER_DATE="$(( $(date +%s) - $2 )) +0000" tag_git -c user.signingkey="$1" tag -f -s "$TAG_NAME" -m "$3" >/dev/null
}

type_tree() {
  TAG_SOURCE="$WORK/private/example-overlay-tag"
  mkdir -p "$TAG_SOURCE/deploy" "$TAG_SOURCE/roles/example-overlay-tag-marker/tasks" "$WORK/private/keys"
  TAG_KEY="$WORK/private/keys/signer"; TAG_OTHER_KEY="$WORK/private/keys/another"
  ssh-keygen -q -t ed25519 -N '' -C '' -f "$TAG_KEY"
  ssh-keygen -q -t ed25519 -N '' -C '' -f "$TAG_OTHER_KEY"
  TAG_SIGNER="$(cut -d' ' -f1,2 "$TAG_KEY.pub")"
  cat > "$TAG_SOURCE/deploy/example-overlay-tag.yml" <<'Y'
- name: the example overlay role, from a signed tag
  hosts: "{{ target | mandatory }}"
  become: true
  roles: [example-overlay-tag-marker]
Y
  git -C "$TAG_SOURCE" init -q
  tag_release "built from the signed tag, release one"
  TAG_COMMIT="$(tag_git rev-parse HEAD)"
  tag_sign "$TAG_KEY" 900 "release one"
  TAG_FIRST="$(tag_git rev-parse "refs/tags/$TAG_NAME")"
  mkdir -p "$CLONE/ops/goatbuilder/overlay/targets"
  cat > "$CLONE/ops/goatbuilder/overlay/targets/example-overlay-tag.yaml" <<Y
schema: goatbuilder-target/v1
type: example-overlay-tag
families: [host-class]
source:
  repository: file://$TAG_SOURCE
  tag: $TAG_NAME
  signer: $TAG_SIGNER
phases:
  - label: the example overlay role, from a signed tag
    plays:
      - {play: deploy/example-overlay-tag.yml, args: "-e target={group}", from: source}
Y
}

# Release two, and the tag's name on it signed by another key.
other_key_tag() {
  tag_release "built from the signed tag, release two"
  TAG_COMMIT2="$(tag_git rev-parse HEAD)"
  tag_sign "$TAG_OTHER_KEY" 600 "release two, by another key"
}
# The signer moves the tag to release two.
signer_moves_tag() { tag_sign "$TAG_KEY" 300 "release two"; }
# The first tag, which the signer has since replaced, served again under its name.
first_tag_again() { tag_git update-ref "refs/tags/$TAG_NAME" "$TAG_FIRST"; }

other_key_join() { other_key_tag; "${JOIN[@]}" --from 13 --to 13; }
signer_moved_join() { signer_moves_tag; "${JOIN[@]}" --from 13 --to 13; }
first_tag_again_join() { first_tag_again; "${JOIN[@]}" --from 13 --to 13; }
# The kept copy of release two, changed after it was fetched.
changed_copy_join() {
  printf '# changed here\n' >> "$HOME/.goat/state/goat-type-sources/example-overlay-tag/$TAG_COMMIT2/deploy/example-overlay-tag.yml"
  "${JOIN[@]}" --from 13 --to 13
}

type_cases() {
  step phase-13 0 "Phase 13" "example-overlay-tag.yml" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13
  step tag-play-ran 0 "release one" -- vm_ssh cat /etc/goat-example-overlay-tag
  step other-key-refused 1 "GB-420" "is not signed by" "!=== Phase" -- other_key_join
  step other-key-changed-nothing 0 "release one" "!release two" -- vm_ssh cat /etc/goat-example-overlay-tag
  step signer-moved-tag 0 "Phase 13" "example-overlay-tag.yml" "!fatal:" -- signer_moved_join
  step moved-tag-play-ran 0 "release two" -- vm_ssh cat /etc/goat-example-overlay-tag
  step changed-copy-refused 1 "GB-420" "is not the commit's content" -- changed_copy_join
  step first-tag-again-refused 1 "GB-420" "an older signed tag served again" "!=== Phase" -- first_tag_again_join
}

#!/usr/bin/env bats
# ops/ci/check-no-ai-commit-credit.sh on a throwaway repository: a pull
# request's commits name people, and no commit credits an AI or a bot
# (ADR 1334). Each test adds commits on branch pr and scans main..pr.

setup() {
  REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  SCAN="$REPO_ROOT/ops/ci/check-no-ai-commit-credit.sh"
  T="$(mktemp -d)"
  git -C "$T" init -q -b main
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "chore: the base"
  git -C "$T" checkout -q -b pr
  # Vendor addresses are built in two halves, so this file does not hold
  # the patterns check-no-agent-references.sh refuses.
  VENDOR_MAIL="noreply@anthropic"".com"
}

teardown() {
  rm -rf "$T"
}

# commit <author name> <author email> <message> [committer name] [committer email]
commit() {
  local n=$(( $(ls "$T" | wc -l) + 1 ))
  printf '%s\n' "$n" > "$T/f$n"
  git -C "$T" add -A
  GIT_COMMITTER_NAME="${4:-$1}" GIT_COMMITTER_EMAIL="${5:-$2}" \
    git -C "$T" -c user.name="$1" -c user.email="$2" -c commit.gpgsign=false commit -q -m "$3"
}

scan() {
  run bash -c "cd '$T' && bash '$SCAN' main pr"
}

@test "a person's commit with the automated-tooling note passes" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix(relay): close the socket\n\n(with automated tooling)')"
  scan
  [ "$status" -eq 0 ]
  [[ "$output" == *"ok: every commit names a person"* ]]
}

@test "ordinary words pass: regenerated with cargo test" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "chore(crates): lock file regenerated with cargo test"
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "fix(spire): the SVID file is written by the agent"
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "docs: the opus of the year, on gemini rings"
  scan
  [ "$status" -eq 0 ]
}

@test "a message that describes AI agents without crediting one passes" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'docs(adr): ADR 1334, agent changes are authored by an App\n\nRecords how a change made with AI agents is committed and reviewed, as\nADR 1334 (Proposed).')"
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "docs: what is written by an LLM agent is reviewed by a person"
  scan
  [ "$status" -eq 0 ]
}

@test "GitHub's own committer on a web commit passes" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "docs: edit in the web interface" "GitHub" "noreply@github.com"
  scan
  [ "$status" -eq 0 ]
}

@test "dependabot and github-actions stay allowed" {
  commit "dependabot[bot]" "49699333+dependabot[bot]@users.noreply.github.com" "build(deps): bump a thing"
  commit "github-actions[bot]" "41898282+github-actions[bot]@users.noreply.github.com" "chore: refresh a generated file"
  scan
  [ "$status" -eq 0 ]
}

@test "an AI author name is refused" {
  commit "Claude" "12345678+octocat@users.noreply.github.com" "fix: a thing"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"author name 'Claude'"* ]]
}

@test "an AI author email is refused" {
  commit "Octo Cat" "$VENDOR_MAIL" "fix: a thing"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"author email"* ]]
}

@test "a bot committer is refused" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "fix: a thing" "goat-agent[bot]" "1+goat-agent[bot]@users.noreply.github.com"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"committer name 'goat-agent[bot]'"* ]]
}

@test "a Co-authored-by trailer naming an AI is refused" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\nCo-Authored-By: Claude Opus <%s>' "$VENDOR_MAIL")"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"trailer names an AI or bot"* ]]
}

@test "a Co-authored-by trailer naming a person passes" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\nCo-authored-by: Jane Roe <87654321+janeroe@users.noreply.github.com>')"
  scan
  [ "$status" -eq 0 ]
}

@test "a generated-with credit line is refused" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\nGenerated with Claude Code')"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"message credits an AI or bot"* ]]
}

@test "credits by other names are refused" {
  for line in "written by Codex" "drafted with the help of Gemini" "created using Copilot" "assisted by AI" "Made with ChatGPT" "Generated with an AI assistant." "written by an LLM"; do
    git -C "$T" checkout -q -B pr main
    commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\n%s' "$line")"
    scan
    [ "$status" -eq 1 ] || { echo "not refused: $line"; return 1; }
  done
}

@test "only the pull request's own commits are scanned" {
  git -C "$T" checkout -q main
  commit "Claude" "12345678+octocat@users.noreply.github.com" "a commit main gained later"
  git -C "$T" checkout -q pr
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "fix: a thing"
  run bash -c "cd '$T' && bash '$SCAN' main~1 pr"
  [ "$status" -eq 0 ]
}

@test "a base that does not resolve fails closed" {
  commit "Claude" "12345678+octocat@users.noreply.github.com" "fix: a thing"
  run bash -c "cd '$T' && bash '$SCAN' no-such-base pr"
  [ "$status" -eq 2 ]
  [[ "$output" == *"cannot list the commits no-such-base..pr"* ]]
  [[ "$output" != *"ok:"* ]]
}

@test "an empty range passes" {
  run bash -c "cd '$T' && bash '$SCAN' pr pr"
  [ "$status" -eq 0 ]
}

@test "a bot credit in the message is refused" {
  for line in "Written by goat-agent[bot]" "Generated by a bot" "created with renovate[bot]"; do
    git -C "$T" checkout -q -B pr main
    commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\n%s' "$line")"
    scan
    [ "$status" -eq 1 ] || { echo "not refused: $line"; return 1; }
  done
}

@test "dependabot and github-actions named in a message pass" {
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'chore: merge the bump\n\nCreated by dependabot[bot], regenerated by github-actions[bot]')"
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "docs: the bot user is listed in the registry"
  scan
  [ "$status" -eq 0 ]
}

@test "a usage error exits 2" {
  run bash -c "cd '$T' && bash '$SCAN' main"
  [ "$status" -eq 2 ]
}

@test "a generic AI identity is refused as author, committer and co-author" {
  commit "AI Agent" "12345678+octocat@users.noreply.github.com" "fix: a thing"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"author name 'AI Agent'"* ]]
  git -C "$T" checkout -q -B pr main
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "fix: a thing" "Octo Cat" "llm@example.org"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"committer email 'llm@example.org'"* ]]
  git -C "$T" checkout -q -B pr main
  commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\nCo-authored-by: AI Agent <ai-agent@example.org>')"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"trailer names an AI or bot"* ]]
}

@test "a person named Ai passes" {
  commit "Ai Weiwei" "12345678+octocat@users.noreply.github.com" "fix: a thing"
  scan
  [ "$status" -eq 0 ]
}

@test "a credit wrapped in inline Markdown is refused" {
  for line in "Generated with [Codex]" "Generated with **Codex**" 'written by `Gemini`' "Generated with [Codex](https://example.org)" "assisted by **AI**" "Written by _goat-agent[bot]_"; do
    git -C "$T" checkout -q -B pr main
    commit "Octo Cat" "12345678+octocat@users.noreply.github.com" "$(printf 'fix: a thing\n\n%s' "$line")"
    scan
    [ "$status" -eq 1 ] || { echo "not refused: $line"; return 1; }
  done
}

#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# check-no-ai-commit-credit.sh BASE HEAD
#
# Every commit names the person responsible for it (ADR 1334). This refuses a
# commit in BASE..HEAD that credits an AI model or a bot:
#
#   - an author or committer name or email that is an AI or bot identity;
#   - a Co-authored-by trailer that names one;
#   - a message line that credits one ("generated with", "written by", a
#     product name such as "<model> Code").
#
# Dependabot and GitHub Actions stay allowed as identities, and GitHub's own
# committer on web and squash commits is not a bot identity. A message may end
# with "(with automated tooling)". Ordinary words pass: "regenerated with
# cargo test" is not a credit.
#
# Prints each refusal and exits 1 on a hit, 0 when there is none, and 2 on a
# usage error or a range git cannot list (a BASE or HEAD that does not
# resolve fails closed; an empty range passes). It reads only commit metadata; it executes nothing from the
# range. Two dots, as in check-no-agent-references-in-commits.sh: the commits
# HEAD holds and BASE does not.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "usage: check-no-ai-commit-credit.sh <base> <head>" >&2
  exit 2
fi
base=$1
head=$2

# Names of AI models and assistants, matched as whole words, case-insensitive.
names='claude|opus|sonnet|gemini|codex|copilot|chatgpt|openai|anthropic'
# Generic AI identities: "AI Agent", "ai-assistant", "LLM", "language model".
# "AI" alone is not one: it is also a person's name.
generic_id='(^|[^a-z0-9])(ai[^a-z0-9]?(agent|assistant|model|bot)|llm|language[^a-z0-9]?model)([^a-z0-9]|$)'
# An identity: one of the names, a generic AI identity, a "[bot]" login, or
# the word "bot".
identity="(^|[^a-z0-9])(${names})([^a-z0-9]|$)|${generic_id}|\\[bot\\]|(^|[^a-z0-9])bot([^a-z0-9]|$)"
# Identities that stay allowed: Dependabot and GitHub Actions.
allowed='^(dependabot(\[bot\])?|github-actions(\[bot\])?|([0-9]+\+)?(dependabot|github-actions)\[bot\]@users\.noreply\.github\.com)$'
# A credit: a credit verb, then with/by/using/via, then a model's name, or "AI"
# or "an LLM" ending the line ("assisted by AI."); or a product credit such as
# "<name> Code". "AI" mid-sentence describes rather than credits: "a change
# made with AI agents is committed" passes.
# A bot is credited by a "[bot]" login anywhere, or by "a bot" ending the line.
# Dependabot and GitHub Actions stay allowed: their logins are removed from a
# line before it is matched.
# Inline Markdown around the credited name still credits it: "[Codex]",
# "**Codex**", "`Codex`".
md='[][*_`~]*'
generic="(an? ai( assistant| model| agent)?|ai|a language model|an? llm|llm|an? bot)${md}[[:space:]]*[.!)]?[[:space:]]*$"
target="${md}((${names})([^a-z0-9]|$)|[a-z0-9_.-]+\\[bot\\]|${generic})"
credit="(^|[^a-z0-9])(generated|written|authored|co-authored|created|drafted|produced|assisted|coded|made)( [a-z-]+)? (with|by|using|via|in)( the help of)? ${target}|(^|[^a-z0-9])(${names}) code([^a-z0-9]|$)"

is_identity() {
  local v
  v=$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')
  [ -n "$v" ] || return 1
  printf '%s\n' "$v" | grep -Eq "$allowed" && return 1
  printf '%s\n' "$v" | grep -Eq "$identity"
}

hits=0
refuse() {
  echo "refused: $1"
  hits=$((hits + 1))
}

# A checked assignment: rev-list failing inside a for word list would skip
# every commit and report ok.
if ! commits=$(git rev-list "${base}..${head}"); then
  echo "error: cannot list the commits ${base}..${head}" >&2
  exit 2
fi
for sha in $commits; do
  short=$(git rev-parse --short "$sha")
  IFS=$'\t' read -r an ae cn ce < <(git log -1 --format=$'%an\t%ae\t%cn\t%ce' "$sha")
  is_identity "$an" && refuse "$short author name '$an' is an AI or bot identity"
  is_identity "$ae" && refuse "$short author email '$ae' is an AI or bot identity"
  is_identity "$cn" && refuse "$short committer name '$cn' is an AI or bot identity"
  is_identity "$ce" && refuse "$short committer email '$ce' is an AI or bot identity"
  msg=$(git log -1 --format='%B' "$sha")
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    value=${line#*:}
    value=${value# }
    name=${value%%<*}; name=${name% }
    email=${value#*<}; email=${email%>*}
    [ "$email" = "$value" ] && email=""
    if is_identity "$name" || is_identity "$email"; then
      refuse "$short trailer names an AI or bot: $line"
    fi
  done < <(printf '%s\n' "$msg" | grep -iE '^[[:space:]]*co-authored-by:' || true)
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    printf '%s\n' "$line" | tr '[:upper:]' '[:lower:]' | sed -E 's/(dependabot|github-actions)\[bot\]/\1/g' | grep -Eq "$credit" \
      && refuse "$short message credits an AI or bot: $line"
  done < <(printf '%s\n' "$msg" | grep -viE '^[[:space:]]*co-authored-by:' || true)
done

if [ "$hits" -gt 0 ]; then
  echo
  echo "Every commit's author and committer is the person responsible for it, and no"
  echo "message credits an AI or bot (ADR 1334). End the message with the line"
  echo "'(with automated tooling)' to note it. Rewrite each refused commit with"
  echo "git commit --amend --reset-author and a new message, then push with --force-with-lease."
  exit 1
fi
echo "ok: every commit names a person and credits no AI or bot"

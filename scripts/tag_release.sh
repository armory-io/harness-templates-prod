#!/usr/bin/env bash
# Tag this repo's merge commit templates-YYYY.MM.DD.N and, if the commit is a promotion, tag the promoted
# sandbox SHA with promoted-YYYY.MM.DD.N in the sandbox repo (parsed from the promotion commit subject).
# STUB for the sandbox half: needs a token with contents:write on the sandbox repo.
set -euo pipefail
sha=$1
day=$(date -u +%Y.%m.%d)
n=$(( $(git tag -l "templates-$day.*" | wc -l) + 1 ))
git tag "templates-$day.$n" "$sha" && git push origin "templates-$day.$n"
src=$(git log -1 --format=%s "$sha" | sed -nE 's/^promote: templates at ([0-9a-f]{40}).*/\1/p')
if [ -n "$src" ]; then
  gh api -X POST repos/armory-io/harness-templates-sandbox/git/refs \
    -f ref="refs/tags/promoted-$day.$n" -f sha="$src"
fi

#!/usr/bin/env bash
# Apply stable.yaml for one account via the v1 set-stable API (Standard Practice: Setting stable).
# usage: set_stable.sh <sandbox|production> <stable.yaml>   env: HARNESS_API_KEY, ACCOUNT
# Idempotent: the API returns early when the version is already stable. Rollback = revert the PR and rerun.
set -euo pipefail
acct_key=$1; file=$2
: "${HARNESS_API_KEY:?}" "${ACCOUNT:?}"
base=${HARNESS_BASE_URL:-https://app.harness.io/gateway}
for kind in pipeline stage step stepgroup; do
  yq -r ".${acct_key}.account.${kind} // {} | to_entries | .[] | .key + \" \" + .value" "$file" |
  while read -r tpl ver; do
    [ -n "$tpl" ] || continue
    echo "stable: $tpl -> $ver"
    curl -fsS -X PUT "$base/v1/templates/$tpl/versions/$ver/stable" \
      -H "x-api-key: $HARNESS_API_KEY" -H "Harness-Account: $ACCOUNT" -H "Content-Type: application/json" \
      -d "{\"comments\": \"stable.yaml @ ${GIT_SHA:-unknown}\"}"
    echo
  done
done

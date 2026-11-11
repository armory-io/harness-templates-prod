#!/usr/bin/env bash
# Apply stable.yaml for one account via the v1 set-stable API (Standard Practice: Setting stable).
# usage: set_stable.sh <sandbox|production> <stable.yaml>   env: HARNESS_API_KEY, ACCOUNT, optional TEMPLATE_ORG (org scope)
# Idempotent: the API returns early when the version is already stable. Rollback = revert the PR and rerun.
set -euo pipefail
acct_key=$1; file=$2
: "${HARNESS_API_KEY:?}" "${ACCOUNT:?}"
base=${HARNESS_BASE_URL:-https://app.harness.io/gateway}
prefix=/v1${TEMPLATE_ORG:+/orgs/$TEMPLATE_ORG}
for kind in pipeline stage step stepgroup; do
  yq -r ".${acct_key}.account.${kind} // {} | to_entries | .[] | .key + \" \" + .value" "$file" |
  while read -r tpl ver; do
    [ -n "$tpl" ] || continue
    echo "stable: $tpl -> $ver"
    # GitX registers a merged version asynchronously (seconds); retry while Harness does not know it yet.
    for attempt in $(seq 1 ${STABLE_RETRIES:-30}); do
      code=$(curl -sS -o /tmp/stable.out -w '%{http_code}' -X PUT "$base$prefix/templates/$tpl/versions/$ver/stable" \
        -H "x-api-key: $HARNESS_API_KEY" -H "Harness-Account: $ACCOUNT" -H "Content-Type: application/json" \
        -d "{\"comments\": \"stable.yaml @ ${GIT_SHA:-unknown}\"}")
      case "$code" in
        2??) cat /tmp/stable.out; echo; break ;;
        404|400) echo "  not registered yet ($code), attempt $attempt"; sleep 10 ;;
        *) cat /tmp/stable.out; echo "stable failed: HTTP $code" >&2; exit 1 ;;
      esac
      [ "$attempt" = "${STABLE_RETRIES:-30}" ] && { cat /tmp/stable.out; echo "stable: $tpl $ver never registered" >&2; exit 1; }
    done
  done
done

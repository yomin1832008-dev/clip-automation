#!/usr/bin/env bash
# alert.sh fail "<what>"  -> open or update the alert issue (you get an email)
# alert.sh ok             -> close any open alert issue
set -uo pipefail
gh label create alert --color B60205 --force >/dev/null 2>&1 || true
open=$(gh issue list --label alert --state open --json number --jq '.[0].number' 2>/dev/null || true)
run_url="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID:-}"
if [ "${1:-}" = "fail" ]; then
  msg="⚠️ ${2:-A pipeline run failed}. Log: ${run_url}

Common causes: an expired Instagram token, a source that yt-dlp cannot download any more, or a campaign that ended. This issue closes itself when a later run works."
  if [ -n "$open" ]; then
    gh issue comment "$open" --body "$msg"
  else
    gh issue create --title "⚠️ Pipeline needs attention" --label alert --body "$msg"
  fi
else
  if [ -n "$open" ]; then
    gh issue close "$open" --comment "✅ Runs are working again: ${run_url}"
  fi
fi

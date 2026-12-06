#!/usr/bin/env bash
# Save state, stats and any config/campaign changes back to the repo.
set -euo pipefail
git config user.name "moment-heist-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for p in state STATS.md config.yaml campaigns; do
  [ -e "$p" ] && git add -A "$p"
done
if git diff --cached --quiet; then
  echo "nothing to save"
  exit 0
fi
git commit -q -m "${1:-pipeline: update state}"
for i in 1 2 3; do
  if git pull -q --rebase -X theirs && git push -q; then exit 0; fi
  git rebase --abort 2>/dev/null || true
  sleep 5
done
echo "could not push state" >&2
exit 1

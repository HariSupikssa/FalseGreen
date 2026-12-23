#!/bin/bash
# Publish sanitized run evidence (log, report, accepted patches) to a public branch every N seconds.
# Usage: tools/publish-evidence.sh <run-id> <worktree-dir> [seconds]   (Git Bash on Windows + WSL run)
export MSYS_NO_PATHCONV=1
RUN=${1:?run id}; EVD=${2:?worktree}; EVERY=${3:-600}
KEY=$(grep -E '^LLM_API_KEY=' "$(dirname "$0")/../.env" | cut -d= -f2-)
while true; do
  mkdir -p "$EVD/runs/evidence/$RUN"
  wsl -d Ubuntu -u root -- bash -c "cd /root/FalseGreen/runs/$RUN && tar cf - run.log morning-report.md patches 2>/dev/null" | tar xf - -C "$EVD/runs/evidence/$RUN" 2>/dev/null
  if [ -n "$KEY" ] && grep -rqF -- "$KEY" "$EVD/runs"; then echo "SECRET FOUND: not publishing" >&2; exit 1; fi
  python "$(dirname "$0")/evidence_status.py" "$EVD/runs/evidence/$RUN/run.log" "$RUN" > "$EVD/STATUS.md"
  git -C "$EVD" add -A
  git -C "$EVD" commit -q -m "evidence: $RUN $(date -u +%H:%M)Z" && git -C "$EVD" push -q fork run-evidence
  sleep "$EVERY"
done

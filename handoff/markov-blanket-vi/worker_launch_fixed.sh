#!/usr/bin/env bash
# Fix for the failure mode that killed the 2026-08-29 haiku fleet.
#
# WHAT WENT WRONG
#   All four `claude -p` workers stopped without doing their task. Worker 1's
#   raw output showed it ASKING FOR APPROVAL on read-only git commands, with
#   nobody there to answer -- print mode has no interactive approver. The other
#   three could not read outside the directory they were launched from.
#
# ROOT CAUSE: two missing flags, not a model or account problem.
#   --add-dir          tool access is scoped to the launch directory unless you
#                      widen it. Every path outside it reads as inaccessible.
#   --permission-mode  without it, a prompt is raised and -p has no one to
#                      answer, so the worker blocks and then reports the block.
#
# Both flags verified against `claude --help` on 2026-08-29.
#
# The --allowedTools allowlist is the safety mechanism here: prefer it over
# --dangerously-skip-permissions, which the CLI's own help recommends only for
# sandboxes with no internet access.

set -euo pipefail

VAULT="${VAULT:-$HOME/EdensGate/workspace}"
INTEGRAL="${INTEGRAL:-$HOME/CoAlembic/IntegralAI}"
SKILLS="${SKILLS:-$HOME/.claude-business/skills}"
REPORT_DIR="${REPORT_DIR:-$VAULT/jobs/worker-reports}"
MODEL="${MODEL:-fable}"   # weekly all-models was at 99% on 2026-08-29; Fable at 44%

usage() { echo "usage: $0 <worker-name> <task-prompt>" >&2; exit 2; }
[ $# -ge 2 ] || usage
NAME="$1"; shift
TASK="$*"

mkdir -p "$REPORT_DIR"
REPORT="$REPORT_DIR/${NAME}.md"

# cwd is the vault, so the worker starts inside the tree it needs.
cd "$VAULT"

nohup claude -p "$TASK

Write your full report to $REPORT. Do not print it to stdout.
Cite every claim as a repo-relative path plus line number. If you cannot reach
a file, say so plainly and stop -- do not infer its contents from its name." \
  --model "$MODEL" \
  --add-dir "$VAULT" \
  --add-dir "$INTEGRAL" \
  --add-dir "$SKILLS" \
  --permission-mode acceptEdits \
  --allowedTools "Read Grep Glob Write Bash(git status:*) Bash(git log:*) Bash(git diff:*) Bash(ls:*) Bash(wc:*)" \
  > "$REPORT_DIR/${NAME}.raw.log" 2>&1 &

echo "launched $NAME (pid $!) model=$MODEL"
echo "  report : $REPORT"
echo "  raw log: $REPORT_DIR/${NAME}.raw.log"

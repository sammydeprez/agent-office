#!/bin/bash
# Forwards one hook event from Claude Code, Codex or Antigravity to the agent office.
# `server.py install` registers it. The event comes as JSON on stdin; the port is the first
# argument and the tool ("codex", "antigravity"; default Claude Code) the second.
# It never blocks or changes a session: when the office is not running, the event is dropped.
input=$(cat)
token_file="$HOME/.claude/state/agent-office-token"
if [ -r "$token_file" ]; then
  printf '%s' "$input" | curl -s -m 1 -o /dev/null -X POST "http://127.0.0.1:${1:-4477}/api/hook" \
    -H "X-Office-Tool: ${2:-claude-code}" \
    -H @<(printf 'X-Office-Token: %s' "$(cat "$token_file")") \
    -H 'Content-Type: application/json' --data-binary @- 2>/dev/null
fi
# Antigravity reads a decision from stdout; these are its "carry on as you were" answers.
if [ "$2" = "antigravity" ]; then
  case "$input" in
    *'"hookEventName":"Stop"'*|*'"hookEventName": "Stop"'*) printf '{"decision":"allow"}' ;;
    *) printf '{}' ;;
  esac
fi
exit 0

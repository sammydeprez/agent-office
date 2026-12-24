#!/bin/bash
# Forwards one hook event from Claude Code, Codex or Antigravity to the agent office.
# `server.py install` registers it. The event comes as JSON on stdin; the port is the first
# argument and the tool ("codex", "antigravity"; default Claude Code) the second.
# It never blocks or changes a session: when the office is not running, the event is dropped.
input=$(cat)
token_file="$HOME/.claude/state/agent-office-token"
# On a second computer, agent-office-remote holds the main office's address.
office="http://127.0.0.1:${1:-4477}"
[ -r "$HOME/.claude/state/agent-office-remote" ] && office=$(head -1 "$HOME/.claude/state/agent-office-remote")
if [ -r "$token_file" ]; then
  printf '%s' "$input" | curl -s -m 2 -o /dev/null -X POST "$office/api/hook" \
    -H "X-Office-Tool: ${2:-claude-code}" \
    -H "X-Office-Machine: ${AGENT_OFFICE_MACHINE:-$(hostname -s)}" \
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

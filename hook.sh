#!/bin/bash
# Forwards one Claude Code or Codex hook event to the agent office. `server.py install`
# registers it. The event comes as JSON on stdin; the port is the first argument and the
# tool ("codex", default Claude Code) the second.
# It prints nothing and always exits 0, so it can never disturb or block a session.
# When the office is not running, the event is simply dropped.
token_file="$HOME/.claude/state/agent-office-token"
[ -r "$token_file" ] || exit 0
curl -s -m 1 -o /dev/null -X POST "http://127.0.0.1:${1:-4477}/api/hook" \
  -H "X-Office-Tool: ${2:-claude-code}" \
  -H @<(printf 'X-Office-Token: %s' "$(cat "$token_file")") \
  -H 'Content-Type: application/json' --data-binary @- 2>/dev/null
exit 0

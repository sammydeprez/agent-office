#!/bin/bash
# Claude Code status line for the agent office.
# Claude Code pipes session JSON to this script after every reply. The plan limits
# (rate_limits) and the session cost are only available here, so this script saves them
# for the office page and prints a short status line.
input=$(cat)
out="$HOME/.claude/state/agent-office-usage.json"

limits=$(printf '%s' "$input" | jq -c '.rate_limits // empty' 2>/dev/null)
if [ -n "$limits" ] && [ "$limits" != "null" ]; then
  tmp="$out.$$"
  printf '{"asOf":%s,"rate_limits":%s}\n' "$(date +%s)" "$limits" > "$tmp" && mv "$tmp" "$out"
fi

# Session cost, for the page's spend panel: one line per session at most every two minutes.
sid=$(printf '%s' "$input" | jq -r 'select(.cost.total_cost_usd != null) | .session_id // empty' 2>/dev/null)
if [ -n "$sid" ]; then
  marks="$HOME/.claude/state/agent-office-cost.d"; mark="$marks/${sid//[^A-Za-z0-9-]/}"
  mkdir -p "$marks"
  if [ ! -e "$mark" ] || [ -n "$(find "$mark" -mmin +2 2>/dev/null)" ]; then
    printf '%s' "$input" | jq -c --argjson now "$(date +%s)" \
      '{timestamp: $now, session_id, cwd: (.workspace.current_dir // .cwd), estimated_cost_usd: .cost.total_cost_usd}' \
      >> "$HOME/.claude/state/agent-office-cost.jsonl" 2>/dev/null && touch "$mark"
  fi
fi

printf '%s' "$input" | jq -r '
  def left(name): if .used_percentage == null then empty else "\(name) left \(100 - .used_percentage | floor)%" end;
  [ ((.workspace.current_dir // .cwd // "") | sub("^" + env.HOME; "~")),
    (.model.display_name // empty),
    (if .context_window.used_percentage then "ctx \(.context_window.used_percentage | floor)%" else empty end),
    ((.rate_limits.five_hour // {}) | left("5h")),
    ((.rate_limits.seven_day // {}) | left("week"))
  ] | map(select(. != "")) | join("  ·  ")' 2>/dev/null

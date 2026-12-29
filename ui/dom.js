// Small helpers for drawing and for talking to the server. Text from outside only goes in as text.

export const prefs = { get: (k, d) => { try { return localStorage.getItem("office." + k) || d; } catch (e) { return d; } },
                       set: (k, v) => { try { localStorage.setItem("office." + k, v); } catch (e) {} } };

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") el.className = v; else if (k === "style") el.style.cssText = v;
    else if (typeof v === "function") el[k] = v; else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
// dates and times as the page writes them; ts in seconds
export const midnight = (t, days = 0) => new Date(t.getFullYear(), t.getMonth(), t.getDate() + days);
export const clock = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
export const date = t => t.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
export function day(ts) {
  const t = new Date(ts * 1000), is = back => midnight(new Date(), -back).toDateString() === t.toDateString();
  return is(0) ? "today" : is(1) ? "yesterday" : date(t);
}
export const dayClock = ts => `${day(ts)} ${clock(ts)}`;
// how long ago, short enough for the end of a row
export function age(ts, now) {
  const s = Math.max(0, now - ts);
  if (s < 90) return "now";
  if (s < 3600) return Math.round(s / 60) + " min";
  if (s < 86400) return Math.round(s / 3600) + " h";
  return Math.round(s / 86400) + " d";
}

export function ago(ts, now) {
  const s = Math.max(0, now - ts);
  if (s < 90) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 86400) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " d ago";
}

// token: the page's own, without it the server refuses the click
export async function post(path, body, token) {
  try {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Office-Token": token }, body: JSON.stringify(body),
      signal: AbortSignal.timeout ? AbortSignal.timeout(30000) : undefined });
    return await r.json();
  } catch (e) { return { ok: false, error: e.name === "TimeoutError" ? "No answer within 30 seconds. It may have worked all the same." : "Server not reachable" }; }
}

const drawn = new WeakMap();
export function once(host, facts, make) {      // redraws only when something changed, so a selection or the focus stays
  const sig = JSON.stringify(facts);
  if (drawn.get(host) !== sig) { drawn.set(host, sig); host.replaceChildren(...make()); }
}
export function place(host, nodes) {           // a node that is already in the right place is not touched
  const focused = document.activeElement;
  for (const old of [...host.children]) if (!nodes.includes(old)) old.remove();
  nodes.forEach((n, i) => { if (host.children[i] !== n) host.insertBefore(n, host.children[i] || null); });
  // moving a node takes the focus from it
  if (focused && focused !== document.activeElement && focused.isConnected && host.contains(focused)) focused.focus({ preventScroll: true });
}

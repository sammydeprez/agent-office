// The one way out for what the Work view sends. For a second after anything was sent nothing else is: the page has
// moved on, and a second click would act on what nobody has read. A message for a session goes only if its address
// still belongs to the session that was named. What the page showed of that session goes along, because the server looks
// at the live one right before it types.

import { guard } from "./guard.js";

// which session this is: an address can be given out again
export const sessionKey = t => (t ? JSON.stringify([t.address, t.agent || "", t.cwd || ""]) : "");

/* Also to the same tool in the same folder. So a session that was once gone, while Herdr answered, stays gone:
   what comes back at its address is another one. see() gets every state; of() names the session that is there now. */
export function createLives() {
  const ended = new Map();                     // sessionKey -> how often it was gone
  let present = new Set();
  return {
    see(terminals, reachable = true) {
      if (!reachable) return;
      const now = new Set(terminals.map(sessionKey));
      for (const key of present) if (!now.has(key)) ended.set(key, (ended.get(key) || 0) + 1);
      present = now;
    },
    of: t => (t ? sessionKey(t) + (ended.get(sessionKey(t)) || "") : ""),
  };
}

/* post(path, body) -> { ok, error }; terminals() -> the sessions as they are now; now() in milliseconds.
   keyOf names a session as above; held() is told each time the waiting starts, to show it. */
export function createSender(post, terminals, now, { keyOf = sessionKey, held: show = () => {} } = {}) {
  const held = guard(now);
  const moved = () => { held.moved(); show(); };
  return {
    quiet: held.quiet,
    moved,
    // who: the key of the session named beside the button, none when it is about no session.
    // null: too soon after the last click, nothing happened.
    async send(path, body, who) {
      if (held.quiet()) return null;
      const t = who && terminals().find(x => x.address === body.address);
      if (who && who !== keyOf(t)) return { ok: false, error: "That session has ended. Nothing was sent." };
      moved();
      const r = await post(path, t ? { ...body, seen: { agent: t.agent, cwd: t.cwd, turn: t.turn, status: t.status } } : body);
      moved();
      return r;
    },
  };
}

// The one way out for what the Work view sends. For a second after anything was sent nothing else is: the page has
// moved on, and a second click would act on what nobody has read. A message for a session goes only if its address
// still belongs to the session that was named.

import { guard } from "./inbox.js";          // the inbox's own guard

// which session this is: an address can be given out again
export const sessionKey = t => (t ? JSON.stringify([t.address, t.agent || "", t.cwd || ""]) : "");

// post(path, body) -> { ok, error }; terminals() -> the sessions as they are now; now() in milliseconds
export function createSender(post, terminals, now) {
  const held = guard(now);
  return {
    quiet: held.quiet,
    moved: held.moved,
    // who: the sessionKey of the session named beside the button, none when it is about no session.
    // null: too soon after the last click, nothing happened.
    async send(path, body, who) {
      if (held.quiet()) return null;
      if (who && who !== sessionKey(terminals().find(t => t.address === body.address)))
        return { ok: false, error: "That session has ended. Nothing was sent." };
      held.moved();
      const r = await post(path, body);
      held.moved();
      return r;
    },
  };
}

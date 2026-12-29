// The drafts you changed, kept in this browser and never sent. One goes an hour after its item was closed,
// wherever that happened, and at the latest 30 days after your last change.

const PREFIX = "office.draft.";
const HOUR = 3600 * 1000, MONTH = 30 * 24 * HOUR;

export function createDrafts(storage = () => localStorage, now = () => Date.now()) {
  const keyOf = item => `${PREFIX}${item.customer}:${item.id}`;
  const read = key => { try { const v = JSON.parse(storage().getItem(key)); return v && typeof v.t === "string" ? v : null; } catch (e) { return null; } };
  const write = (key, v) => { try { if (v) storage().setItem(key, JSON.stringify(v)); else storage().removeItem(key); } catch (e) {} };
  const keys = () => { try { const s = storage(); return Array.from({ length: s.length }, (_, i) => s.key(i)).filter(k => k.startsWith(PREFIX)); } catch (e) { return []; } };
  return {
    changed: item => { const v = read(keyOf(item)); return v ? v.t : null; },
    keep: (item, text) => write(keyOf(item), text === item.draft ? null : { t: text, at: now() }),
    // open(customer, id): true while the item is on a list or put off, false once it is closed, null when its list cannot tell
    sweep(open) {
      for (const key of keys()) {
        const v = read(key), cut = key.lastIndexOf(":");
        if (!v) { write(key, null); continue; }
        const at = v.at ?? now(), is = open(key.slice(PREFIX.length, cut), Number(key.slice(cut + 1)));
        const gone = is ? undefined : is === false ? v.gone ?? now() : v.gone;
        if (now() - at > MONTH || (is === false && now() - gone > HOUR)) write(key, null);
        else if (at !== v.at || gone !== v.gone) write(key, { t: v.t, at, gone });
      }
    },
  };
}

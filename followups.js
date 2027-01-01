// The follow-up lists of all customers: reading, saving, undo, failures and counts. Nothing here draws.
// Summaries, drafts, names and errors come from other people: whoever shows them puts them in as text only.

import { clock, date, day, dayClock } from "./ui/dom.js";

export const SOURCES = { boards: "Boards", jira: "Jira", gitlab: "GitLab", azure: "Azure DevOps", devcenter: "Dev Center", github: "GitHub", slack: "Slack" };
export const GROUPS = [["in_progress", "In progress", true], ["sprint", "Current sprint", true],
                ["assigned", "Other tickets", false], ["created", "Created by you, with someone else", false]];
// what a source that refused the login leaves out
const MISSING = { boards: "Board lines", jira: "Tickets", gitlab: "Merge requests", azure: "Pull requests", devcenter: "Tickets", github: "Pull requests and issues", slack: "Messages" };
// Done on the page is not done in a ticket tracker: said for these
const TRACKERS = ["jira", "devcenter", "github"];
export const onlyHere = source => (TRACKERS.includes(source) ? `Only takes it off this list: nothing changes in ${SOURCES[source]}.` : "");
export const doneText = source => (TRACKERS.includes(source) ? `Done here, not changed in ${SOURCES[source]}` : "Done");
const UNDO_FOR = 3600 * 1000;        // how long a line with Undo stays
const OTHERS_AFTER = 60 * 1000;      // how old the list gets of a customer that is not on the page, because another one is chosen
const OTHERS_AT_ONCE = 3;            // a browser has six connections: a slow customer may not hold up the rest, or a click

const sentence = text => (text ? text.replace(/^[a-z]+(?= )/, w => w[0].toUpperCase() + w.slice(1)).replace(/\.$/, "") + "." : "");
const and = list => (list.length < 2 ? list.join() : list.slice(0, -1).join(", ") + " and " + list[list.length - 1]);
const some = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
const nameOf = source => SOURCES[source] || source;
function dayAt(ts) { const d = day(ts); return `${d === "today" ? "" : d === "yesterday" ? "yesterday " : `on ${d} `}at ${clock(ts)}`; }

/* The state as the page shows it for one customer. What the server only counts for everyone together
   (waiting times, the night, the week) is left out; `only` tells the views so. */
export function forCustomer(d, customer) {
  const mine = list => (list || []).filter(x => x.customer === customer.id);
  const workspaces = mine(d.workspaces), terminals = mine(d.terminals), here = new Set(terminals.map(t => t.address));
  const total = x => (x.byCustomer || []).find(r => r.customer === customer.id) || { today: 0, week: 0 };
  const spend = x => ({ ...x, today: total(x).today, week: total(x).week, byProject: mine(x.byProject) });
  const hasTicket = (list, test) => list.some(ws => ws.tickets.some(t => test(t, ws)));
  const live = e => (e.via === "subagent" || e.status === "working" ? "working" : e.status === "blocked" || e.status === "error" ? "blocked" : "present");
  const agents = d.agents.map(a => {
    const now = mine(a.now), states = now.map(e => (e.via === "report" ? "recent" : live(e)));
    let last = null;
    for (const ws of workspaces) for (const t of ws.tickets) for (const r of t.reports)
      if (r.agent === a.name && (!last || r.mtime > last.mtime)) last = { ...r, ticket: t.id, repo: ws.repo, customer: ws.customer };
    return { ...a, now, last, state: ["blocked", "working", "recent", "present"].find(s => states.includes(s)) || "away" };
  });
  const costs = w => t => w.startsWith(t.id + " has cost ");      // the only warning that is about one ticket
  return { ...d, only: customer, workspaces, terminals, agents, targets: mine(d.targets),
    questions: { open: mine(d.questions.open), history: mine(d.questions.history) },
    cost: d.cost && d.cost.today != null ? spend(d.cost) : d.cost, codex: d.codex && spend(d.codex),
    discussions: (d.discussions || []).filter(t => (t.item ? t.item.customer === customer.id : workspaces.some(ws => ws.path === t.ticket.ws))),
    stuck: (d.stuck || []).filter(x => here.has(x.address)),
    warnings: (d.warnings || []).filter(w => hasTicket(workspaces, costs(w)) || !hasTicket(d.workspaces, costs(w))),
    today: { ...d.today, events: d.today.events.filter(e => e.ticket && hasTicket(workspaces, (t, ws) => t.id === e.ticket && ws.repo === e.repo)) },
    week: [], night: null };
}

/* post(path, body) -> { ok, error } sends a click; token is the page's, for reading; now() is in
   milliseconds; onChange() is called whenever a list or the failures changed. */
export function createLists({ post, token, fetch, now = () => Date.now(), onChange = () => {} }) {
  let all = { customers: [], brokenCustomers: [] }, wanted = "", timer = 0;
  let shown = null, visits = 0;        // the chosen customer's list, and how often that changed
  let lost = [];                       // failures of clicks whose customer is no longer the chosen one
  const lists = new Map();             // customer id -> what is known of that list: never one customer's list under another's name
  const said = new Map();              // customer id and item id -> its messages, as long as the item is the same
  function known(id) {
    if (!lists.has(id)) lists.set(id, { id, data: null, failed: "",       // the last list, and why there is no newer one
      readAt: 0, reading: false, again: false, saving: 0, changes: 0, starting: false,
      due: false, timer: 0 });         // under "All customers": to be read as soon as there is room
    return lists.get(id);
  }
  const customer = id => all.customers.find(c => c.id === id);
  const find = id => (customer(id) ? known(id) : null);
  const own = id => (id ? all.customers.filter(c => c.id === id) : all.customers).map(c => known(c.id));
  const nameFor = id => (customer(id) || {}).name || id;
  const tagged = (l, it) => ({ ...it, customer: l.id, customerName: nameFor(l.id) });
  const listOf = (l, key) => (!l.data ? [] : key === "closed" ? l.data.closedForYou : l.data.parts[key] || []);
  const old = d => d.checkedAt == null || d.checkedAt < d.plannedAt;
  // what went wrong or was left out; when that is nothing, an empty list is really empty
  function unchecked(l) {
    const d = l.data, out = [];
    if (!d) return [l.failed ? "the list could not be read" : "the list is not read yet"];
    const names = test => and(d.sources.filter(test).map(s => nameOf(s.name))), were = list => (list.includes(" and ") ? "were" : "was");
    const not = names(s => !s.incomplete && (s.error || s.okAt == null)), half = names(s => s.incomplete);
    if (l.failed) out.push("this list may be old");
    if (d.lastError) out.push("the last check stopped"); else if (old(d)) out.push("the last check is old");
    if (not) out.push(`${not} ${were(not)} not checked`);
    if (half) out.push(`${half} ${were(half)} not read completely`);
    if (d.left || d.notJudged) out.push("not every message was judged");
    if (d.boardProblems.length) out.push("not every board was read");
    return out;
  }
  const complete = l => !unchecked(l).length;
  const waiting = l => listOf(l, "waiting_on_you").filter(i => !i.old).length;
  const olderThan = l => listOf(l, "waiting_on_you").filter(i => i.old).length;
  const amount = (n, sure, reading) => (sure ? String(n) : n ? n + "+" : reading ? "…" : "?");
  // n: what waits and is new; older: what waits longer than two weeks, not in n
  function count(id) {
    if (id && !customer(id)) return { n: 0, older: 0, sure: false, reading: false,     // never "nothing": its list cannot be read
      words: (all.brokenCustomers || []).some(b => b.id === id) ? "this customer's settings cannot be used" : "not everything was checked" };
    const mine = own(id), n = mine.reduce((sum, l) => sum + waiting(l), 0), older = mine.reduce((sum, l) => sum + olderThan(l), 0);
    const reading = mine.some(l => !l.data && !l.failed) && mine.every(l => l.data || !l.failed);
    const sure = mine.every(complete) && (!!id || !(all.brokenCustomers || []).length);
    const words = [n && `${n} waiting on you`, !n && sure && (older ? `nothing new waiting on you, ${older} older` : "nothing waiting on you"),
                   !n && !sure && older && `${older} older waiting on you`,
                   !sure && (reading ? "still reading the follow-ups" : "not everything was checked")].filter(Boolean).join(", ");
    return { n, older, sure, reading, words };
  }

  /* ---------- reading the list ---------- */
  async function load(l) {
    if (lists.get(l.id) !== l) return;                  // that customer is gone
    if (l.reading) { l.again = true; return; }
    l.reading = true; l.again = false; l.due = false; clearTimeout(l.timer); if (l === shown) clearTimeout(timer);
    const seen = l.changes;
    let got = null, why = "";
    try {
      const r = await fetch("/api/followups?customer=" + encodeURIComponent(l.id), { headers: { "X-Office-Token": token },
        signal: AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined });
      const body = await r.json();
      if (r.ok) got = body; else why = body.error || "Failed";
    } catch (e) { why = "Server not reachable"; }
    l.reading = false; l.readAt = now();
    if (l.saving) return;                               // the click that is being saved reads it again
    if (seen !== l.changes) return load(l);             // from before that click
    l.failed = why;
    if (got) {
      // after a check a message may have been edited or taken away; between two checks none changes
      const checks = d => JSON.stringify([d.checkedAt, d.lastError, d.sources]);
      if (l.data && checks(l.data) !== checks(got)) for (const k of [...said.keys()]) if (k.startsWith(l.id + " ")) said.delete(k);
      l.data = got;
    }
    onChange();
    if (l === shown && l.again) load(l);
    else if (l === shown && l.data && l.data.running) timer = setTimeout(() => { if (!globalThis.document?.hidden && l === shown) load(l); }, 5000);
    else if (!shown && l.data && l.data.running) l.timer = setTimeout(() => {
      if (!globalThis.document?.hidden && !shown && lists.get(l.id) === l) { l.due = true; others(); } }, 5000);
    others();
  }
  /* The customers that are not chosen. Under "All customers" their items are all on the page and can be clicked, so they are read
     as often as a chosen one; next to a chosen one only their numbers show, and a list of a minute old will do. */
  function others() {
    const rest = all.customers.map(c => known(c.id)).filter(l => l !== shown).sort((a, b) => a.readAt - b.readAt);
    let room = OTHERS_AT_ONCE - rest.filter(l => l.reading).length;
    for (const l of rest) {
      const after = l.failed || (l.data && l.data.running) ? 5000 : OTHERS_AFTER;
      if (room > 0 && !l.reading && !l.saving && (l.due || now() - l.readAt >= after)) { room--; load(l); }
    }
  }

  // One click on the server. `saved` changes the list it belongs to, also when another customer is chosen by now;
  // the caller gets the answer, and a failure it can no longer show where it happened is kept for failures().
  async function save(l, path, body, what, saved) {
    const visit = visits, run = path.endsWith("/refresh");
    if (run) { l.starting = true; onChange(); } else l.saving++;       // a list that is read during a start is still right
    const r = await post(path, { customer: l.id, ...body });
    if (run) l.starting = false; else l.saving--;
    l.changes++;
    const result = { ok: !!r.ok, error: r.ok ? "" : r.error || "Failed" };
    if (r.ok) saved();
    else if (visit !== visits) missed(l.id, `${what}: ${result.error}`);
    onChange();
    if (!l.saving) load(l);
    return result;
  }
  const unknown = () => Promise.resolve({ ok: false, error: "That customer is not known." });
  // a click that failed when its customer was no longer chosen
  function missed(id, text) {
    if (!all.customers.length) return;
    lost.push({ text: `${customer(id) ? customer(id).name : id || "All"}: ${text}` });
    onChange();
  }

  function move(l, it, from, to) {
    if (!l.data) return;
    const without = listOf(l, from).filter(x => x.id !== it.id);
    if (from === "closed") l.data.closedForYou = without; else if (from) l.data.parts[from] = without;
    if (to) l.data.parts[to] = [...listOf(l, to).filter(x => x.id !== it.id), it].sort((a, b) => a.id - b.id);
  }
  // what you clicked away, the newest first: the server keeps it for an hour, and a click shows before the list is read again
  const mineOf = l => (l.data && l.data.closedByYou) || [];
  function clicked(l, it, state, until) {
    if (!l.data) return;
    l.data.closedByYou = mineOf(l).filter(x => x.id !== it.id);
    l.data.later = (l.data.later || []).filter(x => x !== it.id);
    if (!state) return;
    l.data.closedByYou.unshift({ ...it, state, until: until || null, closedAt: now() / 1000 });
    if (state === "snoozed") l.data.later.push(it.id);
  }
  const lineOf = it => (it.state === "snoozed" ? `Hidden until ${date(new Date(it.until * 1000))}`
    : it.state === "not_mine" ? "Not mine" : doneText(it.source));
  /* name: of the button, for the message when saving fails */
  function act(item, action, { until, name } = {}) {
    const l = find(item.customer);
    if (!l) return unknown();
    const button = name || { done: "Done", not_mine: "Not mine", reopen: "Undo", snooze: "Hide" }[action];
    return save(l, "/api/followups/act", { item: item.id, action, ...(until ? { until } : {}) }, `"${button}" was not saved for "${item.summary}"`, () => {
      if (action === "reopen") { clicked(l, item); move(l, item, "closed", item.part); }
      else { move(l, item, item.part, null); clicked(l, item, { done: "done", not_mine: "not_mine", snooze: "snoozed" }[action], until); }
    });
  }
  function refresh(id) {
    const l = find(id);
    if (!l) return unknown();
    return save(l, "/api/followups/refresh", {}, "Refresh did not start", () => { if (l.data) l.data.running = true; });
  }
  // switches a Slack channel on or off for the next checks
  function setChannel(id, channel, on) {
    const l = find(id);
    if (!l) return unknown();
    const channelNow = () => l.data && l.data.channels.find(c => c.id === channel);
    return save(l, "/api/followups/channel", { channel, on }, `The switch of the channel ${(channelNow() || { name: channel }).name} was not saved`,
      () => { if (channelNow()) channelNow().on = on; });
  }

  async function read(path) {
    try {
      const r = await fetch(path, { headers: { "X-Office-Token": token }, signal: AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined });
      const body = await r.json();
      return r.ok ? body : { error: body.error || "Failed" };
    } catch (e) { return { error: "Server not reachable" }; }
  }
  // the messages an item is about; read once, and again when the item changed or reading failed
  function messages(item) {
    const key = item.customer + " " + item.id, sig = JSON.stringify([item.at, item.since, item.summary, item.draft, item.link]);
    let entry = said.get(key);
    if (!entry || entry.sig !== sig) {
      entry = { sig };
      said.set(key, entry);
      entry.got = read(`/api/followups/item?customer=${encodeURIComponent(item.customer)}&item=${item.id}`).then(got => {
        if (got.error && said.get(key) === entry) said.delete(key);
        return got;
      });
    }
    return entry.got;
  }

  // what is missing because of this source, and what to do about it
  function sourceAdvice(s) {
    const until = `New items from ${nameOf(s.name)} are missing until`;
    if (/customer\.json/.test(s.error)) return `${until} that is corrected. Then press Refresh.`;
    // it has no token in the Keychain: the Azure command line signs it in
    if (s.name === "azure" && /az login/.test(s.error)) return `${until} that is done. Then press Refresh.`;
    if (s.name === "azure" && /\(403\)/.test(s.error)) return `${MISSING.azure} may be missing or out of date. Check that the account of az login may read the project, then Refresh.`;
    if (s.name === "devcenter" && /server\.py sign-in|Keychain/.test(s.error)) return `${until} that is solved. Then press Refresh.`;
    if (s.name !== "devcenter" && /\((401|403)\)|Keychain/.test(s.error)) return `${MISSING[s.name] || "Items"} may be missing or out of date. Renew the token in the Keychain, then Refresh.`;
    return `${until} it works again. The next check tries again.`;
  }
  // what is wrong with a list, for the details behind the warning line: [[title, text]]
  function wrongWith(l) {
    const out = [], text = (a, ...b) => out.push([a, b.filter(Boolean).join(" ")]), d = l.data;
    if (l.failed) text(d ? "This list may be old: it could not be read again" : "The list could not be read", sentence(l.failed), "The page keeps trying.");
    if (!d) return out;
    const from = d.workedAt != null ? `The list below is from the check of ${dayClock(d.workedAt)}.` : "No check has worked yet.";
    if (d.lastError) text(`The last check stopped ${dayAt(d.lastError.at)}: ${d.lastError.text}`, from, "Refresh to try again.");
    else if (d.checkedAt != null && old(d) && !d.running) text(`The check of ${dayClock(d.plannedAt)} has not run`, from, "Refresh to check now.");
    for (const s of d.sources) if (s.incomplete) text(`${nameOf(s.name)} is not complete`, sentence(s.error),
        /could not be read$/.test(s.error) && `${/(^|\. )1 Slack message could/.test(s.error) ? "It is" : "They are"} not in the list below: look in Slack.`);
      else if (s.error) text(`${nameOf(s.name)} failed${s.failedSince ? ` since ${dayClock(s.failedSince)}` : ""}`, sentence(s.error), sourceAdvice(s));
    if (d.left || d.notJudged) text(d.left ? `${some(d.left, "message")} not judged yet` : "Not every message was judged", sentence(d.notJudged),
      `${d.left === 1 ? "It is" : "They are"} not in the list below.`,
      d.notJudged.startsWith("budget_usd") ? "Raise the budget in Settings, then Refresh." : "The next check tries again; Refresh does it now.");
    for (const b of d.boardProblems)
      text(`The board of ${b.path.replace(/\/\.agent-work\/board\.md$/, "").split("/").slice(-2).join("/")} was not read`, `${b.path} · ${sentence(b.error)}`,
        "Where it differs from Jira is not in the list below. Correct the file, then Refresh.");
    return out;
  }

  return {
    // the state of the server, and the customer that is chosen ("" = all). Call it on every state and every choice.
    setState(d, choice = "") {
      all = d;
      const id = customer(choice) ? choice : "";
      for (const k of [...lists.keys()]) if (!customer(k)) lists.delete(k);
      for (const k of [...said.keys()]) if (!customer(k.split(" ")[0])) said.delete(k);
      if (choice !== wanted) { wanted = choice; lost = []; }      // another choice starts with a clean sheet
      if (id !== (shown ? shown.id : "") || (id && lists.get(id) !== shown)) {
        shown = id ? known(id) : null; visits++;
        clearTimeout(timer);
      }
      for (const c of all.customers) known(c.id).due = !shown;
      if (shown) load(shown);             // the state arrives right after every change, and every few seconds
      others();
    },
    offline() {
      const fine = [...lists.values()].filter(l => !l.failed);
      if (fine.length) { fine.forEach(l => { l.failed = "Server not reachable"; }); onChange(); }
    },
    list(id) {
      const l = find(id);
      return l && { id, name: nameFor(id), data: l.data, failed: l.failed, running: l.starting || !!(l.data && l.data.running),
                    checkedAt: l.data ? l.data.checkedAt : null };
    },
    items: (part, id) => own(id).flatMap(l => listOf(l, part).map(it => tagged(l, it))),
    closedByMe: id => own(id).flatMap(l => mineOf(l).filter(it => now() - it.closedAt * 1000 <= UNDO_FOR).reverse()
      .map(it => ({ item: tagged(l, it), what: lineOf(it), at: it.closedAt }))),
    count,
    unchecked: id => (find(id) ? unchecked(find(id)) : id ? ["its settings cannot be used"] : []),
    problems: id => (find(id) ? wrongWith(find(id)) : []),
    act,
    undo: item => act(item, "reopen"),
    refresh,
    setChannel,
    messages,
    failures: () => [...lost],
    dismissFailures() { lost = []; onChange(); },
    // the project manager at the front desk of a customer's room
    desk(id) {
      const l = find(id);
      if (!l) return null;
      const data = l.data, n = waiting(l), older = olderThan(l), sure = complete(l);
      return { id: "pm:" + id, name: nameFor(id) + " PM", state: data && data.running ? "working" : "present",
        says: !data ? (l.failed ? "List not read" : "Reading the list") : n ? `${amount(n, sure)} wait${n === 1 && sure ? "s" : ""} on you`
          : sure ? (older ? `Nothing new waits on you, ${older} older` : "Nothing waits on you") : data.checkedAt == null ? "Not checked yet" : "Not everything checked" };
    },
  };
}

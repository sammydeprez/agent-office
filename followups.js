// The customers on the page: the switch, the view of one customer, and that customer's follow-ups.
// createFollowups(...) returns { update(state), offline(), leave(), desk(), nothing(), missed(customer, text) }.
// Summaries, drafts, names and errors come from other people: they go in as text only, through h().

const SOURCES = { boards: "Boards", jira: "Jira", gitlab: "GitLab", github: "GitHub", slack: "Slack" };
const PARTS = [["waiting_on_you", "Waiting on you"], ["waiting_on_them", "You're waiting on"], ["to_do", "Still to do"],
               ["news", "New and changed"], ["closed", "Closed for you"]];
const GROUPS = [["in_progress", "In progress", true], ["sprint", "Current sprint", true],
                ["assigned", "Other tickets", false], ["created", "Created by you, with someone else", false]];
// what a source that refused the login leaves out
const MISSING = { boards: "Board lines", jira: "Tickets", gitlab: "Merge requests", github: "Pull requests", slack: "Messages" };
const ONLY_HERE = "Only takes it off this list: nothing changes in Jira.";
const UNDO_FOR = 3600 * 1000;        // how long a line with Undo stays
const OTHERS_AFTER = 60 * 1000;      // how old the list of a customer that is not chosen gets before it is read again
const OTHERS_AT_ONCE = 3;            // a browser has six connections: a slow customer may not hold up the rest, or a click

const midnight = (t, days = 0) => new Date(t.getFullYear(), t.getMonth(), t.getDate() + days);
const clock = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const date = t => t.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
function day(ts) {
  const t = new Date(ts * 1000), is = back => midnight(new Date(), -back).toDateString() === t.toDateString();
  return is(0) ? "today" : is(1) ? "yesterday" : date(t);
}
const dayClock = ts => `${day(ts)} ${clock(ts)}`;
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
    stuck: (d.stuck || []).filter(x => here.has(x.address)),
    warnings: (d.warnings || []).filter(w => hasTicket(workspaces, costs(w)) || !hasTicket(d.workspaces, costs(w))),
    today: { ...d.today, events: d.today.events.filter(e => e.ticket && hasTicket(workspaces, (t, ws) => t.id === e.ticket && ws.repo === e.repo)) },
    week: [], night: null };
}

export function createFollowups({ h, item, ago, post, token, prefs, partTabs, redraw, onList }) {
  const el = id => document.getElementById(id);
  let all = null, wanted = prefs.get("customer", ""), part = PARTS[0][0], timer = 0;
  const lists = new Map();             // customer id -> what is known of that list: never one customer's list under another's name
  let shown = null, visits = 0;        // the one that is on the page, and how often that changed
  const cards = new Map();
  function known(id) {
    if (!lists.has(id)) lists.set(id, { id, data: null, failed: "",       // the last list, and why there is no newer one
      readAt: 0, reading: false, again: false, saving: 0, changes: 0, starting: false,
      gone: new Map() });              // what you just clicked away, with Undo in its place
    return lists.get(id);
  }

  /* ---------- the parts that stay; only what is in them changes ---------- */
  const tab = el("tab-followups"), badge = el("followups-count"), bar = el("customers");
  const pick = h("section", { class: "panel" }, h("h2", {}, "Follow-ups"), h("div", { class: "empty" }, "Pick a customer above to see the follow-ups."), h("div", { class: "fpick" }));
  const broken = h("section", { class: "panel" });
  const title = h("h2", { tabindex: "-1" }), checked = h("span", { class: "src", role: "status", tabindex: "-1" }), said = h("span", { class: "err", role: "alert" });
  const refresh = h("button", { class: "btn", type: "button", onclick: startRun }, "Refresh");
  const sources = h("div", { class: "chips" }), wrong = h("div", {});
  const head = h("section", { class: "panel" }, h("div", { class: "fhead" }, title, checked, refresh), said, sources, wrong);
  const tabs = h("div", { class: "ptabs", role: "tablist", "aria-label": "Part of the follow-ups" });
  const parts = PARTS.map(([key, name]) => {
    const list = h("div", {}), empty = h("div", { class: "empty" }), note = h("div", { class: "src", role: "status" }), heading = h("h2", { tabindex: "-1" });
    const groups = key !== "to_do" ? [] : GROUPS.map(([id, label, open]) => {
      const inside = h("div", {}), summary = h("summary", {});
      return { id, label, inside, summary, box: h("details", { class: "fgroup", ...(open ? { open: "" } : {}) }, summary, inside) };
    });
    return { key, name, list, empty, note, heading, groups, box: h("section", { class: "panel", "data-p": key }, heading, note, list, groups.map(g => g.box), empty) };
  });
  const cols = h("div", { class: "cols" }, h("div", {}, parts.slice(0, 2).map(p => p.box)), h("div", {}, parts.slice(2).map(p => p.box)));
  el("followups").replaceChildren(broken, pick, head, tabs, cols);
  const channelList = h("div", {}), channelNote = h("p", { class: "hint" }), channelErr = h("span", { class: "err", role: "alert" }), channelTitle = h("h2", {});
  const channels = h("section", { class: "panel compose fchannels", hidden: "" }, channelTitle, channelNote, channelList, channelErr);
  el("settings").append(channels);
  const missedLines = h("div", { class: "missed", role: "alert" });
  bar.after(missedLines);

  const chosen = () => (all && all.customers.find(c => c.id === wanted)) || null;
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
  const asked = id => all.questions.open.filter(q => q.ask && (id === undefined || q.customer === id)).length;
  const waiting = l => listOf(l, "waiting_on_you").length;
  const amount = (n, sure, reading) => (sure ? String(n) : n ? n + "+" : reading ? "…" : "?");
  // the number on the switch: questions of agents plus items that wait on you
  function standing(own, id) {
    const questions = asked(id), items = own.reduce((n, l) => n + waiting(l), 0), n = questions + items;
    const reading = own.some(l => !l.data && !l.failed) && own.every(l => l.data || !l.failed);
    const sure = own.every(complete) && (id !== undefined || !(all.brokenCustomers || []).length);
    const words = [questions && some(questions, "question") + " for you", items && `${items} waiting on you`, !n && sure && "nothing waiting on you",
                   !sure && (reading ? "still reading the follow-ups" : "not everything was checked")].filter(Boolean).join(", ");
    return { n, words, text: amount(n, sure, reading) };
  }

  const drawn = new Map();
  function once(host, facts, make) {      // redraws only when something changed, so a selection or the focus stays
    const sig = JSON.stringify(facts);
    if (drawn.get(host) !== sig) { drawn.set(host, sig); host.replaceChildren(...make()); }
  }
  function place(host, nodes) {           // a node that is already in the right place is not touched
    for (const old of [...host.children]) if (!nodes.includes(old)) old.remove();
    nodes.forEach((n, i) => { if (host.children[i] !== n) host.insertBefore(n, host.children[i] || null); });
  }
  const lost = () => !document.activeElement || document.activeElement === document.body || document.activeElement.disabled;

  /* ---------- the customer switch ---------- */
  function drawSwitch(c) {
    const list = all.customers;
    bar.hidden = !list.length; el("page").classList.toggle("with-customers", !!list.length);
    tab.hidden = !list.length && !(all.brokenCustomers || []).length;
    once(bar, list.map(x => [x.id, x.name]), () => [["", "All"], ...list.map(x => [x.id, x.name])].map(([id, name]) =>
      h("button", { class: "fchip", type: "button", "data-id": id, onclick: () => choose(id) }, name, h("span", { class: "count" }))));
    for (const b of bar.children) {
      const id = b.dataset.id, own = id ? [known(id)] : list.map(x => known(x.id)), { n, words, text } = standing(own, id || undefined);
      const label = `${b.firstChild.data}: ${words}`, count = b.lastChild, on = id === (c ? c.id : "");
      const tip = words + (id && !on ? ". This number can be up to a minute old." : "");      // see others()
      b.setAttribute("aria-pressed", String(on));
      if (b.title !== tip) { b.title = tip; b.setAttribute("aria-label", label); }
      if (count.textContent !== text) count.textContent = text;
      count.classList.toggle("zero", !n);
    }
    // with many customers the chosen one can be out of sight; scrolls the bar only, not the page
    const on = bar.querySelector('[aria-pressed="true"]'), fresh = JSON.stringify([c && c.id, list.map(x => x.id)]), number = c ? on.lastChild.textContent : "";
    if (on && (fresh !== inView || (number !== inNumber && Date.now() - scrolled > 1000))) {
      bar.scrollLeft += on.getBoundingClientRect().left - bar.getBoundingClientRect().left - (bar.clientWidth - on.offsetWidth) / 2;
      centred = bar.scrollLeft;
    }
    inView = fresh; inNumber = number;
  }
  let inView = "", inNumber = "", centred = 0, scrolled = 0;      // scrolled: when you last moved the bar yourself
  bar.addEventListener("scroll", () => { if (Math.abs(bar.scrollLeft - centred) > 1) scrolled = Date.now(); }, { passive: true });
  function choose(id) { wanted = id; prefs.set("customer", id); missedLines.replaceChildren(); redraw(); }
  // a click that failed when its customer was no longer on the page
  function missed(id, text) {
    if (!all || !all.customers.length) return;
    const c = all.customers.find(x => x.id === id);
    missedLines.append(h("p", {}, `${c ? c.name : id || "All"}: ${text}`));
  }
  function drawPick() {
    const host = pick.querySelector(".fpick");
    once(host, all.customers.map(c => [c.id, c.name]), () => all.customers.map(c =>
      h("button", { class: "btn", type: "button", onclick: () => { choose(c.id); title.focus({ preventScroll: true }); } })));
    all.customers.forEach((c, i) => {
      const l = known(c.id), questions = asked(c.id), n = waiting(l), sure = complete(l);
      const list = !l.data ? (l.failed ? "the list could not be read" : "reading the list…") : l.data.checkedAt == null ? "not checked yet"
        : n ? `${n} waiting on you` : questions ? "" : sure ? "nothing waiting on you" : "nothing found, but not everything was checked";
      const words = [questions && some(questions, "question") + " for you", list,
                     (questions || n) && l.data && l.data.checkedAt != null && !sure && "not everything was checked"].filter(Boolean).join(", ");
      const text = `${c.name}: ${words}`, b = host.children[i];
      if (b.textContent !== text) b.textContent = text;
    });
  }

  /* ---------- reading the list ---------- */
  async function load(l) {
    if (lists.get(l.id) !== l) return;                  // that customer is gone
    if (l.reading) { l.again = true; return; }
    l.reading = true; l.again = false; if (l === shown) clearTimeout(timer);
    const seen = l.changes;
    let got = null, why = "";
    try {
      const r = await fetch("/api/followups?customer=" + encodeURIComponent(l.id), { headers: { "X-Office-Token": token },
        signal: AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined });
      const body = await r.json();
      if (r.ok) got = body; else why = body.error || "Failed";
    } catch (e) { why = "Server not reachable"; }
    l.reading = false; l.readAt = Date.now();
    if (l.saving) return;                               // the click that is being saved reads it again
    if (seen !== l.changes) return load(l);             // from before that click
    l.failed = why;
    if (got) {
      l.data = got;
      for (const i of PARTS.flatMap(([key]) => listOf(l, key))) l.gone.delete(i.id);       // it is back, for example with a new message
    }
    draw(); onList();
    if (l === shown && l.again) load(l);
    else if (l === shown && l.data && l.data.running) timer = setTimeout(() => { if (!document.hidden && l === shown) load(l); }, 5000);
    others();
  }
  // the customers that are not chosen: only their numbers show, so a list of a minute old will do
  function others() {
    const rest = all.customers.map(c => known(c.id)).filter(l => l !== shown);
    let room = OTHERS_AT_ONCE - rest.filter(l => l.reading).length;
    for (const l of rest) {
      const after = l.failed || (l.data && l.data.running) ? 5000 : OTHERS_AFTER;
      if (room > 0 && !l.reading && !l.saving && Date.now() - l.readAt >= after) { room--; load(l); }
    }
  }

  // One click on the server. `saved` changes the list it belongs to, also when another customer is on the page by now;
  // `then` and `wrong` are for the page, and only run while it still shows what was clicked.
  async function save(path, body, what, { saved, then, wrong }) {
    const l = shown, visit = visits, run = path.endsWith("/refresh");
    if (run) l.starting = true; else l.saving++;       // a list that is read during a start is still right
    const r = await post(path, { customer: l.id, ...body });
    if (run) l.starting = false; else l.saving--;
    l.changes++;
    if (r.ok) { saved(l); draw(); onList(); }
    if (visit === visits) { if (r.ok) then(); else wrong(r.error || "Failed"); }
    else if (!r.ok) missed(l.id, `${what}: ${r.error || "Failed"}`);
    if (!l.saving) load(l);
  }
  function startRun() {
    said.textContent = ""; refresh.disabled = true;
    save("/api/followups/refresh", {}, "Refresh did not start", { saved: l => { if (l.data) l.data.running = true; },
      then: () => { if (lost()) checked.focus({ preventScroll: true }); },
      wrong: why => { said.textContent = "Not started: " + why; refresh.disabled = false; if (lost()) refresh.focus({ preventScroll: true }); } });
  }

  /* ---------- one item ---------- */
  function move(l, it, from, to) {
    if (!l.data) return;
    const without = listOf(l, from).filter(x => x.id !== it.id);
    if (from === "closed") l.data.closedForYou = without; else if (from) l.data.parts[from] = without;
    if (to) l.data.parts[to] = [...listOf(l, to).filter(x => x.id !== it.id), it].sort((a, b) => a.id - b.id);
  }
  function button(label, about, onclick) { return h("button", { class: "btn", type: "button", "aria-describedby": about, onclick }, label); }

  function card(key) {
    const about = "fu-" + key, closed = key[0] === "c";
    const summary = h("div", { id: about, class: "what" }), src = h("div", { class: "src" }), err = h("span", { class: "err", role: "alert" });
    const open = h("a", { class: "btn", target: "_blank", rel: "noopener noreferrer", "aria-describedby": about }, "Open");
    const row = h("div", { class: "row" }), box = h("div", { class: "fitem" }, summary, src, row);
    let it = null;
    const act = (action, name, what, until) => {        // name: of the button
      const buttons = [...box.querySelectorAll("button")], had = document.activeElement, mine = it;
      buttons.forEach(b => { b.disabled = true; }); err.textContent = "";
      save("/api/followups/act", { item: mine.id, action, ...(until ? { until } : {}) }, `"${name}" was not saved for "${mine.summary}"`, {
        saved: l => { if (closed) move(l, mine, "closed", mine.part); else { move(l, mine, mine.part, null); l.gone.set(mine.id, { it: mine, what, at: Date.now() }); } },
        then: () => {
          buttons.forEach(b => { b.disabled = false; });
          if (closed) {
            const p = parts.find(x => x.key === "closed");
            p.note.textContent = `Back under ${PARTS.find(x => x[0] === mine.part)[1]}: ${mine.summary}`;
            if (lost()) (p.list.querySelector("button") || p.heading).focus({ preventScroll: true });
          } else {
            openForm(false); day1.value = "";
            if (lost() && cards.has("g" + mine.id)) cards.get("g" + mine.id).box.querySelector("button").focus({ preventScroll: true });
          }
        },
        wrong: why => {
          buttons.forEach(b => { b.disabled = false; });
          err.textContent = "Not saved: " + why;
          if (lost()) had.focus({ preventScroll: true });
        } });
    };
    if (closed) row.append(open, button("Undo", about, () => act("reopen", "Undo")), err);
    const later = (t, name, what) => act("snooze", name, what, t.getTime() / 1000);
    const pre = h("pre", {}), copied = h("span", { class: "src", role: "status" });
    const copy = button("Copy", about, async () => {
      copied.textContent = "";
      try { await navigator.clipboard.writeText(pre.textContent); copied.textContent = "Copied. Nothing was sent."; }
      catch (e) { getSelection().selectAllChildren(pre); copied.textContent = "Could not copy. The draft is selected, so you can copy it yourself."; }
    });
    const draft = h("div", { hidden: "" }, pre, h("div", { class: "row" }, copy, copied));
    const show = button("Show draft", about, () => { draft.hidden = !draft.hidden; drawDraft(); });
    const drawDraft = () => { show.textContent = draft.hidden ? "Show draft" : "Hide draft"; };
    const day1 = h("input", { type: "date", "aria-label": "Hide until", oninput: () => { err.textContent = ""; } });
    const form = h("form", { class: "row", hidden: "", novalidate: "", onsubmit: e => {
      e.preventDefault();
      const [y, m, d] = day1.value.split("-").map(Number), t = new Date(y, m - 1, d);
      if (!day1.value || !(t >= midnight(new Date(), 1))) { err.textContent = "Pick a date after today."; day1.focus(); return; }
      later(t, "Hide", `Hidden until ${date(t)}`);
    }, onkeydown: e => { if (e.key === "Escape") { e.preventDefault(); openForm(false); when.focus(); } } },
      h("span", { class: "src" }, "Hide until"), day1, h("button", { class: "btn primary", type: "submit" }, "Hide"));
    const openForm = open => { form.hidden = !open; when.setAttribute("aria-expanded", String(open)); err.textContent = ""; };
    const when = button("Pick a date", about, () => {
      openForm(form.hidden);
      const t = midnight(new Date(), 1), two = n => String(n).padStart(2, "0");
      day1.min = `${t.getFullYear()}-${two(t.getMonth() + 1)}-${two(t.getDate())}`;
      if (!form.hidden) day1.focus();
    });
    when.setAttribute("aria-expanded", "false");
    const here = h("span", { id: about + "-here", hidden: "" }, ONLY_HERE);
    const done = button("Done", about, () => act("done", "Done", it.source === "jira" ? "Done here, not changed in Jira" : "Done"));
    if (!closed) {       // Show draft comes last, so that the others have the same place on every item
      row.append(open, done, here, h("span", { class: "laters" }, button("Tomorrow", about, () => later(midnight(new Date(), 1), "Tomorrow", "Hidden until tomorrow")),
        when, button("Not mine", about, () => act("not_mine", "Not mine", "Not mine"))), show, err);
      row.after(form, draft);
    }
    return { box, first: () => box.querySelector(closed ? "button" : "button:not([hidden])"), update(next) {
      it = next;
      if (summary.textContent !== it.summary) summary.textContent = it.summary;
      src.textContent = [SOURCES[it.source] || it.source, it.author, it.at ? ago(it.at, Date.now() / 1000) : ""].filter(Boolean).join(" · ");
      const safe = typeof it.link === "string" && it.link.startsWith("https://");
      open.hidden = !safe; if (safe) open.setAttribute("href", it.link); else open.removeAttribute("href");
      show.hidden = !it.draft; if (!it.draft) draft.hidden = true;
      if (pre.textContent !== it.draft) { pre.textContent = it.draft; copied.textContent = ""; }
      drawDraft();
      const ticket = it.source === "jira";
      done.title = ticket ? ONLY_HERE : "";
      done.setAttribute("aria-describedby", ticket ? `${about} ${here.id}` : about);
    } };
  }
  function goneLine(key) {        // stands where the item was, so the focus and a second thought stay there
    const about = "fu-" + key, text = h("span", { id: about, class: "src" }), err = h("span", { class: "err", role: "alert" });
    let it = null;
    const undo = button("Undo", about, () => {
      const mine = it;
      undo.disabled = true; err.textContent = "";
      save("/api/followups/act", { item: mine.id, action: "reopen" }, `"Undo" was not saved for "${mine.summary}"`, {
        saved: l => { l.gone.delete(mine.id); move(l, mine, null, mine.part); },
        then: () => { undo.disabled = false; if (lost() && cards.has("o" + mine.id)) cards.get("o" + mine.id).first().focus({ preventScroll: true }); },
        wrong: why => { undo.disabled = false; err.textContent = "Not saved: " + why; if (lost()) undo.focus({ preventScroll: true }); } });
    });
    return { box: h("div", { class: "fitem fgone" }, h("div", { class: "row" }, undo, text, err)),
      update(next) { it = next; text.textContent = `${shown.gone.get(it.id).what}: ${it.summary}`; } };
  }

  /* ---------- drawing ---------- */
  function drawPart(p, used) {
    const rows = listOf(shown, p.key).map(it => [it, (p.key === "closed" ? "c" : "o") + it.id]);
    for (const [id, g] of shown.gone) if (g.it.part === p.key) rows.push([g.it, "g" + id]);
    rows.sort((a, b) => a[0].id - b[0].id);
    const node = ([it, key]) => {
      if (!cards.has(key)) cards.set(key, key[0] === "g" ? goneLine(key) : card(key));
      const c = cards.get(key); used.add(key); c.update(it); return c.box;
    };
    const groups = p.groups.map(g => g.id), count = list => list.filter(([, key]) => key[0] !== "g").length;
    place(p.list, rows.filter(([it]) => !groups.includes(it.group)).map(node));
    for (const g of p.groups) {
      const list = rows.filter(([it]) => it.group === g.id);
      place(g.inside, list.map(node));
      g.box.hidden = !list.length; g.summary.textContent = `${g.label} (${count(list)})`;
    }
    const n = count(rows);
    p.heading.textContent = `${p.name} (${n})`;
    p.empty.hidden = n > 0;
    const not = unchecked(shown);
    p.empty.textContent = !not.length ? "Nothing here" : shown.data.checkedAt == null ? "Not checked yet" : `Nothing found, but ${and(not)}.`;
    return n;
  }
  // what is missing because of this source, and what to do about it
  function sourceAdvice(s) {
    const until = `New items from ${nameOf(s.name)} are missing until`;
    if (/customer\.json/.test(s.error)) return `${until} that is corrected. Then press Refresh.`;
    if (/\((401|403)\)|Keychain/.test(s.error)) return `${MISSING[s.name] || "Items"} may be missing or out of date. Renew the token in the Keychain, then Refresh.`;
    return `${until} it works again. The next check tries again.`;
  }
  function problems(l) {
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
      d.notJudged.startsWith("budget_usd") ? "Raise budget_usd in customer.json, then Refresh." : "The next check tries again; Refresh does it now.");
    for (const b of d.boardProblems)
      text(`The board of ${b.path.replace(/\/\.agent-work\/board\.md$/, "").split("/").slice(-2).join("/")} was not read`, `${b.path} · ${sentence(b.error)}`,
        "Where it differs from Jira is not in the list below. Correct the file, then Refresh.");
    return out;
  }
  function draw() {
    if (!all) return;
    const c = chosen(), bad = all.brokenCustomers || [], root = el("followups"), l = shown, data = l && l.data;
    drawSwitch(c); drawPick();
    broken.hidden = !bad.length;
    once(broken, bad, () => [h("h2", {}, "Customers that cannot be used"), ...bad.map(b => item("fail", b.id, b.error))]);
    pick.hidden = !!c || !all.customers.length; head.hidden = !c; cols.hidden = tabs.hidden = !c || !data;
    drawChannels(c);
    badge.hidden = !c || !data;
    if (badge.hidden) tab.removeAttribute("aria-label");
    if (!c) return;
    const had = document.activeElement, box = root.contains(had) && had.closest(".fitem"), section = box && box.closest("[data-p]");
    const index = section ? [...section.querySelectorAll(".fitem")].indexOf(box) : -1;

    title.textContent = "Follow-ups · " + c.name;
    const running = !!(data && data.running), at = data && data.checkedAt;
    const words = running ? "Checking…" : !data ? (l.failed ? "" : "Loading…") : at == null ? "Not checked yet" : `Checked ${dayClock(at)}`;
    if (checked.textContent !== words) checked.textContent = words;
    refresh.disabled = running || l.starting;
    if (!refresh.disabled && had === checked && data) refresh.focus({ preventScroll: true });       // back to where Refresh was pressed
    const fine = data ? data.sources.filter(s => !s.error) : [];
    once(sources, fine.map(s => [s.name, s.okAt != null]), () => fine.map(s =>
      h("span", { class: "chip" + (s.okAt != null ? " pass" : "") }, `${SOURCES[s.name] || s.name} ${s.okAt != null ? "ok" : "not checked yet"}`)));
    const list = problems(l);
    once(wrong, list, () => list.map(([a, b]) => item("fail", a, b)));
    if (!data) return;

    for (const [id, g] of l.gone) if (Date.now() - g.at > UNDO_FOR) l.gone.delete(id);
    const used = new Set(), counts = parts.map(p => drawPart(p, used));
    for (const key of cards.keys()) if (!used.has(key) && !l.gone.has(+key.slice(1))) cards.delete(key);
    const sure = complete(l);
    badge.textContent = amount(counts[0], sure);
    badge.classList.toggle("zero", !counts[0]);
    badge.title = sure ? "Waiting on you" : "Waiting on you. Not everything was checked.";
    tab.setAttribute("aria-label", `Follow-ups, ${counts[0]} waiting on you${sure ? "" : ", not everything was checked"}`);
    const onTab = tabs.contains(had);
    once(tabs, [part, counts], () => {
      partTabs(tabs, PARTS.map(([, name], i) => [name, h("small", {}, String(counts[i]))]), PARTS.findIndex(p => p[0] === part), i => {
        part = PARTS[i][0]; draw(); tabs.querySelector('[aria-selected="true"]').scrollIntoView({ block: "nearest", inline: "center" });
      });
      return [...tabs.childNodes];
    });
    if (onTab && lost()) tabs.querySelector('[aria-selected="true"]').focus({ preventScroll: true });
    for (const p of parts) p.box.classList.toggle("fother", p.key !== part);      // on a phone only the chosen part shows
    if (index >= 0 && document.activeElement !== had) {                            // the item moved, or it left the list
      if (had.isConnected && !had.disabled) had.focus({ preventScroll: true });
      else {
        const left = [...section.querySelectorAll(".fitem")], next = left[Math.min(index, left.length - 1)];
        const to = next && next.querySelector("button:not([disabled]):not([hidden])");
        if (to) to.focus({ preventScroll: true });
        if (lost()) section.querySelector("h2").focus({ preventScroll: true });
      }
    }
  }

  /* ---------- Settings: which Slack channels are read ---------- */
  function drawChannels(c) {
    const data = shown && shown.data, slack = data && data.sources.some(s => s.name === "slack");
    channels.hidden = !all.customers.length || (!!c && !!data && !slack);
    channelTitle.textContent = "Slack channels" + (c ? " · " + c.name : "");
    channelNote.textContent = !c ? "Pick a customer above to choose which channels are read."
      : !data ? (shown.failed ? "The channels could not be read: " + shown.failed : "Loading…")
      : data.channels.length ? "A channel that is switched off is not read from the next check on. What is already on the list stays."
      : "No channels known yet. They appear after a check that reads Slack.";
    const list = c && data ? [...data.channels].sort((a, b) => a.name.localeCompare(b.name)) : [];
    once(channelList, [visits, list.map(x => [x.id, x.name])], () => list.map(x => {
      const box = h("input", { type: "checkbox", role: "switch", "data-id": x.id, onchange: () => {
        const on = box.checked;
        box.disabled = true; channelErr.textContent = "";
        save("/api/followups/channel", { channel: x.id, on }, `The switch of the channel ${x.name} was not saved`, {
          saved: l => { const known = l.data && l.data.channels.find(y => y.id === x.id); if (known) known.on = on; },
          then: () => { box.disabled = false; if (lost()) box.focus({ preventScroll: true }); },
          wrong: why => { box.disabled = false; box.checked = !on; channelErr.textContent = `Not saved: ${why}`; if (lost()) box.focus({ preventScroll: true }); } });
      } });
      return h("label", { class: "setting fchannel" }, h("span", {}, x.name), box);
    }));
    for (const box of channelList.querySelectorAll("input")) if (!box.disabled) box.checked = list.find(x => x.id === box.dataset.id).on;
  }

  return {
    // takes the whole state, and returns what the other views show of it
    update(d) {
      all = d;
      const c = chosen(), id = c ? c.id : "";
      for (const known of [...lists.keys()]) if (!d.customers.some(x => x.id === known)) lists.delete(known);
      if (id !== (shown ? shown.id : "") || (c && lists.get(id) !== shown)) {
        shown = c ? known(id) : null; visits++;
        cards.clear(); said.textContent = channelErr.textContent = "";
        for (const p of parts) p.note.textContent = "";
        clearTimeout(timer);
      }
      draw();
      if (c) load(shown);               // the state arrives right after every change, and every few seconds
      others();
      return c ? forCustomer(d, c) : d;
    },
    offline() {
      const fine = [...lists.values()].filter(l => !l.failed);
      if (fine.length) { fine.forEach(l => { l.failed = "Server not reachable"; }); draw(); onList(); }
    },
    leave() { for (const p of parts) p.note.textContent = ""; },
    missed,
    // what the page says when no agent has a question: only "nothing" when that is known
    nothing() {
      if (!all || !all.customers.length) return "Nothing is waiting on you.";
      const c = chosen(), own = c ? [known(c.id)] : all.customers.map(x => known(x.id)), items = own.reduce((n, l) => n + waiting(l), 0);
      const elsewhere = c ? asked() - asked(c.id) : 0;
      return `${items || !own.every(complete) ? "No agent" : "Nothing"} is waiting on you${c ? " for " + c.name : ""}.`
        + (items ? ` ${some(items, "follow-up")} wait${items === 1 ? "s" : ""} on you.` : "")
        + (elsewhere ? ` ${some(elsewhere, "question")} elsewhere: choose All.` : "");
    },
    // the project manager at the front desk of a customer's room
    desk() {
      const c = chosen();
      if (!c) return null;
      const l = known(c.id), data = l.data, n = waiting(l), sure = complete(l);
      return { id: "pm:" + c.id, name: c.name + " PM", state: data && data.running ? "working" : "present",
        says: !data ? (l.failed ? "List not read" : "Reading the list") : n ? `${amount(n, sure)} wait${n === 1 && sure ? "s" : ""} on you`
          : sure ? "Nothing waits on you" : data.checkedAt == null ? "Not checked yet" : "Not everything checked" };
    },
  };
}

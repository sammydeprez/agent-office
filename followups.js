// The customers on the page: the switch, the view of one customer, and that customer's follow-ups.
// createFollowups(...) returns { update(state), offline(), leave(), desk() }.
// Summaries, drafts, names and errors come from other people: they go in as text only, through h().

const SOURCES = { boards: "Boards", jira: "Jira", gitlab: "GitLab", github: "GitHub", slack: "Slack" };
const PARTS = [["waiting_on_you", "Waiting on you"], ["waiting_on_them", "You're waiting on"], ["to_do", "Still to do"],
               ["news", "New and changed"], ["closed", "Closed for you"]];
const GROUPS = [["in_progress", "In progress", true], ["sprint", "Current sprint", true],
                ["assigned", "Other tickets", false], ["created", "Created by you, with someone else", false]];
const UNDO_FOR = 3600 * 1000;        // how long a line with Undo stays when the tab stays open

const midnight = (t, days = 0) => new Date(t.getFullYear(), t.getMonth(), t.getDate() + days);
const clock = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const date = t => t.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
function day(ts) {
  const t = new Date(ts * 1000), is = back => midnight(new Date(), -back).toDateString() === t.toDateString();
  return is(0) ? "today" : is(1) ? "yesterday" : date(t);
}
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
  let all = null, wanted = prefs.get("customer", ""), current = "";      // the state, the choice, and whose list this is
  let data = null, failed = "";                                         // the last list, and why there is no newer one
  let loading = false, again = false, saving = 0, changes = 0, timer = 0, part = PARTS[0][0];
  const cards = new Map(), gone = new Map();                             // gone: what you just clicked away, with Undo in its place

  /* ---------- the parts that stay; only what is in them changes ---------- */
  const tab = el("tab-followups"), badge = el("followups-count"), bar = el("customers");
  const pick = h("section", { class: "panel" }, h("h2", {}, "Follow-ups"), h("div", { class: "empty" }, "Pick a customer above to see the follow-ups."));
  const broken = h("section", { class: "panel" });
  const title = h("h2", {}), checked = h("span", { class: "src", role: "status", tabindex: "-1" }), said = h("span", { class: "err", role: "alert" });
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
  const channels = h("section", { class: "panel compose", hidden: "" }, channelTitle, channelNote, channelList, channelErr);
  el("settings").append(channels);

  const chosen = () => (all && all.customers.find(c => c.id === wanted)) || null;
  // nothing went wrong and nothing was left out, so an empty list is really empty
  const complete = () => !!data && !failed && data.checkedAt != null && !data.lastError && !data.left && !data.notJudged
    && !data.boardProblems.length && data.sources.every(s => !s.error && s.okAt != null);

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
      h("button", { class: "fchip", type: "button", "data-id": id, onclick: () => { wanted = id; prefs.set("customer", id); redraw(); } }, name)));
    for (const b of bar.children) b.setAttribute("aria-pressed", String(b.dataset.id === (c ? c.id : "")));
  }

  /* ---------- reading the list ---------- */
  async function load() {
    if (loading) { again = true; return; }
    loading = true; again = false; clearTimeout(timer);
    const id = current, seen = changes;
    let got = null, why = "";
    try {
      const r = await fetch("/api/followups?customer=" + encodeURIComponent(id), { headers: { "X-Office-Token": token },
        signal: AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined });
      const body = await r.json();
      if (r.ok) got = body; else why = body.error || "Failed";
    } catch (e) { why = "Server not reachable"; }
    loading = false;
    if (saving) return;                                 // the click that is being saved reads it again
    if (id !== current || seen !== changes) { if (current) load(); return; }      // from before the switch or the click
    failed = why;
    if (got) {
      data = got;
      for (const i of PARTS.flatMap(([key]) => listOf(key))) gone.delete(i.id);       // it is back, for example with a new message
    }
    draw(); onList();
    if (again) load();
    else if (data && data.running) timer = setTimeout(() => { if (!document.hidden && current) load(); }, 5000);
  }
  const listOf = key => (!data ? [] : key === "closed" ? data.closedForYou : data.parts[key] || []);

  // one change on the server; `then` runs when it was saved
  async function save(path, body, then, sayWrong) {
    const id = current;
    saving++;
    const r = await post(path, { customer: id, ...body });
    saving--; changes++;
    if (id === current) { if (r.ok) then(); else sayWrong(r.error || "Failed"); }
    if (current && !saving) load();
  }
  async function startRun() {
    said.textContent = ""; refresh.disabled = true;
    await save("/api/followups/refresh", {}, () => { if (data) data.running = true; draw(); checked.focus({ preventScroll: true }); },
      why => { said.textContent = "Not started: " + why; refresh.disabled = false; if (lost()) refresh.focus(); });
  }

  /* ---------- one item ---------- */
  function move(it, from, to) {
    const without = listOf(from).filter(x => x.id !== it.id);
    if (from === "closed") data.closedForYou = without; else if (from) data.parts[from] = without;
    if (to) data.parts[to] = [...listOf(to).filter(x => x.id !== it.id), it].sort((a, b) => a.id - b.id);
  }
  function button(label, about, onclick) { return h("button", { class: "btn", type: "button", "aria-describedby": about, onclick }, label); }

  function card(key) {
    const about = "fu-" + key, closed = key[0] === "c";
    const summary = h("div", { id: about }), src = h("div", { class: "src" }), err = h("span", { class: "err", role: "alert" });
    const open = h("a", { class: "btn", target: "_blank", rel: "noopener noreferrer", "aria-describedby": about }, "Open");
    const row = h("div", { class: "row" }), box = h("div", { class: "fitem" }, summary, src, row);
    let it = null;
    const act = (action, what, until) => {
      const buttons = [...box.querySelectorAll("button")], had = document.activeElement;
      buttons.forEach(b => { b.disabled = true; }); err.textContent = "";
      save("/api/followups/act", { item: it.id, action, ...(until ? { until } : {}) }, () => {
        buttons.forEach(b => { b.disabled = false; });
        if (closed) {
          move(it, "closed", it.part);
          const p = parts.find(x => x.key === "closed");
          p.note.textContent = `Back under ${PARTS.find(x => x[0] === it.part)[1]}: ${it.summary}`;
          draw(); onList();
          if (lost()) (p.list.querySelector("button") || p.heading).focus();
        } else {
          move(it, it.part, null); gone.set(it.id, { it, what, at: Date.now() });
          form.hidden = true; day1.value = ""; when.setAttribute("aria-expanded", "false");
          draw(); onList();
          if (lost() || !had.isConnected) cards.get("g" + it.id).box.querySelector("button").focus();
        }
      }, why => {
        buttons.forEach(b => { b.disabled = false; });
        err.textContent = "Not saved: " + why;
        if (lost()) had.focus();
      });
    };
    if (closed) row.append(open, button("Undo", about, () => act("reopen")), err);
    const later = (t, what) => act("snooze", what, t.getTime() / 1000);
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
      later(t, `Hidden until ${date(t)}`);
    } }, h("span", { class: "src" }, "Hide until"), day1, h("button", { class: "btn primary", type: "submit" }, "Hide"));
    const when = button("Pick a date", about, () => {
      form.hidden = !form.hidden; when.setAttribute("aria-expanded", String(!form.hidden)); err.textContent = "";
      const t = midnight(new Date(), 1), two = n => String(n).padStart(2, "0");
      day1.min = `${t.getFullYear()}-${two(t.getMonth() + 1)}-${two(t.getDate())}`;
      if (!form.hidden) day1.focus();
    });
    when.setAttribute("aria-expanded", "false");
    if (!closed) {
      row.append(open, show, button("Done", about, () => act("done", "Done")),
        button("Tomorrow", about, () => later(midnight(new Date(), 1), "Hidden until tomorrow")), when, button("Not mine", about, () => act("not_mine", "Not mine")), err);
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
    } };
  }
  function goneLine(key) {        // stands where the item was, so the focus and a second thought stay there
    const about = "fu-" + key, text = h("span", { id: about, class: "src" }), err = h("span", { class: "err", role: "alert" });
    let it = null;
    const undo = button("Undo", about, () => {
      undo.disabled = true; err.textContent = "";
      save("/api/followups/act", { item: it.id, action: "reopen" }, () => {
        undo.disabled = false;
        gone.delete(it.id); move(it, null, it.part); draw(); onList();
        if (lost() || !undo.isConnected) cards.get("o" + it.id).first().focus();
      }, why => { undo.disabled = false; err.textContent = "Not saved: " + why; if (lost()) undo.focus(); });
    });
    return { box: h("div", { class: "fitem fgone" }, h("div", { class: "row" }, undo, text, err)),
      update(next) { it = next; text.textContent = `${gone.get(it.id).what}: ${it.summary}`; } };
  }

  /* ---------- drawing ---------- */
  function drawPart(p, used) {
    const rows = listOf(p.key).map(it => [it, (p.key === "closed" ? "c" : "o") + it.id]);
    for (const [id, g] of gone) if (g.it.part === p.key) rows.push([g.it, "g" + id]);
    rows.sort((a, b) => a[0].id - b[0].id);
    const node = ([it, key]) => {
      if (!cards.has(key)) cards.set(key, key[0] === "g" ? goneLine(key) : card(key));
      const c = cards.get(key); used.add(key); c.update(it); return c.box;
    };
    const known = p.groups.map(g => g.id), count = list => list.filter(([, key]) => key[0] !== "g").length;
    place(p.list, rows.filter(([it]) => !known.includes(it.group)).map(node));
    for (const g of p.groups) {
      const list = rows.filter(([it]) => it.group === g.id);
      place(g.inside, list.map(node));
      g.box.hidden = !list.length; g.summary.textContent = `${g.label} (${count(list)})`;
    }
    const n = count(rows);
    p.heading.textContent = `${p.name} (${n})`;
    p.empty.hidden = n > 0;
    p.empty.textContent = complete() ? "Nothing here" : data && data.checkedAt == null ? "Not checked yet" : "Nothing found, but not everything was checked. See the top of this page.";
    return n;
  }
  function problems() {
    const out = [], text = (a, b) => out.push([a, b || ""]);
    if (failed) text(data ? "This list may be old: it could not be read again" : "The list could not be read", failed);
    if (!data) return out;
    if (data.lastError) text(`The last check stopped ${dayAt(data.lastError.at)}: ${data.lastError.text}`);
    for (const s of data.sources) if (s.error)
      text(`${SOURCES[s.name] || s.name} failed${s.failedSince ? ` since ${day(s.failedSince)} ${clock(s.failedSince)}` : ""}`, s.error);
    if (data.left) text(`${data.left} message${data.left === 1 ? "" : "s"} not judged yet`, data.notJudged);
    else if (data.notJudged) text("Not every message was judged", data.notJudged);
    for (const b of data.boardProblems)
      text(`The board of ${b.path.replace(/\/\.agent-work\/board\.md$/, "").split("/").slice(-2).join("/")} was not read`, `${b.path} · ${b.error}`);
    return out;
  }
  function draw() {
    const c = chosen(), bad = (all && all.brokenCustomers) || [], root = el("followups");
    broken.hidden = !bad.length;
    once(broken, bad, () => [h("h2", {}, "Customers that cannot be used"), ...bad.map(b => item("fail", b.id, b.error))]);
    pick.hidden = !!c || !all || !all.customers.length; head.hidden = !c; cols.hidden = tabs.hidden = !c || !data;
    drawChannels(c);
    badge.hidden = !c || !data;
    if (!c) return;
    const had = document.activeElement, box = root.contains(had) && had.closest(".fitem"), section = box && box.closest("[data-p]");
    const index = section ? [...section.querySelectorAll(".fitem")].indexOf(box) : -1;

    title.textContent = "Follow-ups · " + c.name;
    const running = !!(data && data.running), at = data && data.checkedAt;
    const words = running ? "Checking…" : !data ? (failed ? "" : "Loading…") : at == null ? "Not checked yet" : `Checked ${day(at)} ${clock(at)}`;
    if (checked.textContent !== words) checked.textContent = words;
    refresh.disabled = running;
    if (!running && had === checked && data) refresh.focus({ preventScroll: true });       // back to where Refresh was pressed
    const fine = data ? data.sources.filter(s => !s.error) : [];
    once(sources, fine.map(s => [s.name, s.okAt != null]), () => fine.map(s =>
      h("span", { class: "chip" + (s.okAt != null ? " pass" : "") }, `${SOURCES[s.name] || s.name} ${s.okAt != null ? "ok" : "not checked yet"}`)));
    const list = problems();
    once(wrong, list, () => list.map(([a, b]) => item("fail", a, b)));
    if (!data) return;

    for (const [id, g] of gone) if (Date.now() - g.at > UNDO_FOR) gone.delete(id);
    const used = new Set(), counts = parts.map(p => drawPart(p, used));
    for (const key of cards.keys()) if (!used.has(key) && !gone.has(+key.slice(1))) cards.delete(key);
    badge.textContent = counts[0] || complete() ? String(counts[0]) : "?";
    badge.classList.toggle("zero", !counts[0]);
    badge.title = complete() ? "Waiting on you" : "Waiting on you. Not everything was checked.";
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
    const some = !!all && all.customers.length > 0, slack = data && data.sources.some(s => s.name === "slack");
    channels.hidden = !some || (!!c && !!data && !slack);
    channelTitle.textContent = "Slack channels" + (c ? " · " + c.name : "");
    channelNote.textContent = !c ? "Pick a customer above to choose which channels are read."
      : !data ? (failed ? "The channels could not be read: " + failed : "Loading…")
      : data.channels.length ? "A channel that is switched off is not read from the next check on. What is already on the list stays."
      : "No channels known yet. They appear after a check that reads Slack.";
    const list = c && data ? [...data.channels].sort((a, b) => a.name.localeCompare(b.name)) : [];
    once(channelList, list.map(x => [x.id, x.name]), () => list.map(x => {
      const box = h("input", { type: "checkbox", role: "switch", "data-id": x.id, onchange: () => {
        const on = box.checked;
        box.disabled = true; channelErr.textContent = "";
        save("/api/followups/channel", { channel: x.id, on }, () => { data.channels.find(y => y.id === x.id).on = on; box.disabled = false; if (lost()) box.focus(); },
          why => { box.disabled = false; box.checked = !on; channelErr.textContent = `Not saved: ${why}`; if (lost()) box.focus(); });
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
      drawSwitch(c);
      if (id !== current) {             // never a moment of one customer's list under another's name
        current = id; data = null; failed = ""; gone.clear(); cards.clear(); said.textContent = channelErr.textContent = "";
        for (const p of parts) p.note.textContent = "";
        clearTimeout(timer);
      }
      draw();
      if (c) load();                    // the state arrives right after every change, and every few seconds
      return c ? forCustomer(d, c) : d;
    },
    offline() { if (current && !failed) { failed = "Server not reachable"; draw(); onList(); } },
    leave() { if (gone.size) { gone.clear(); draw(); } for (const p of parts) p.note.textContent = ""; },
    // the project manager at the front desk of a customer's room
    desk() {
      const c = chosen();
      if (!c) return null;
      const n = listOf("waiting_on_you").length;
      return { id: "pm:" + c.id, name: c.name + " PM", state: data && data.running ? "working" : "present",
        says: !data ? (failed ? "List not read" : "Reading the list") : n ? `${n} wait${n === 1 ? "s" : ""} on you`
          : complete() ? "Nothing waits on you" : data.checkedAt == null ? "Not checked yet" : "Not everything checked" };
    },
  };
}

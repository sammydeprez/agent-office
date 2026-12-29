// The inbox: what waits on you, agents and people in one list. rows() and standing() only work things out;
// createInbox() draws. Titles, names and summaries come from other people: they go in as text only.

import { h, age, dayClock, place, once } from "./dom.js";
import { SOURCES, GROUPS } from "../followups.js";
import { createReading } from "./reading.js";

export const INBOX_PARTS = [["waiting_on_you", "Waiting on you"], ["to_do", "To do"], ["waiting_on_them", "Waiting on others"], ["news", "News"]];
const many = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;

// The one number of the badge, the first filter and the customer select: agents that ask plus people not older than two weeks
export function standing(d, lists, customer) {
  const questions = d.questions.open.filter(q => q.ask && (!customer || q.customer === customer)).length;
  const { n: people, older, sure, reading } = lists.count(customer), n = questions + people;
  const words = [questions && `${many(questions, "question")} for you`, people && `${people} waiting on you`,
                 !n && sure && (older ? `nothing new waiting on you, ${older} older` : "nothing waiting on you"),
                 !sure && (reading ? "still reading the follow-ups" : "not everything was checked")].filter(Boolean).join(", ");
  return { n, older, sure, reading, words, questions, text: sure ? String(n) : n ? n + "+" : reading ? "…" : "?" };
}

/* The groups of one part, in order. `count` is what the filter shows: not the older, finished or closed ones.
   While searching nothing is folded. Board lines are a text match and are not in the inbox. */
export function rows(d, lists, part, customer, search) {
  const nameOf = id => (d.customers.find(c => c.id === id) || {}).name || "";
  const words = (search || "").toLowerCase().split(/\s+/).filter(Boolean);
  const found = r => words.every(w => [r.who, r.text, r.q ? "terminal " + r.q.address : SOURCES[r.item.source] || r.item.source, r.customerName].join(" ").toLowerCase().includes(w));
  const asked = q => ({ key: "q:" + q.id, kind: q.ask ? "agent" : "told", who: q.name, text: q.title, ts: q.askedAt,
                        customer: q.customer || "", customerName: nameOf(q.customer), q });
  const of = (kind, item, what) => ({ key: `i:${item.customer}:${item.id}`, kind, who: item.author || SOURCES[item.source] || item.source,
    text: item.summary, ts: item.since ?? item.at, customer: item.customer, customerName: item.customerName, item, what });
  const newest = (a, b) => b.ts - a.ts;
  const groups = [];
  let count = 0;
  const add = (id, title, list, { folded = false, counted = false } = {}) => {
    const kept = list.filter(found);
    if (counted) count += kept.length;
    if (kept.length) groups.push({ id, title, folded: folded && !words.length, rows: kept });
  };
  const items = lists.items(part, customer), fresh = items.filter(i => !i.old).map(i => of("item", i)).sort(newest);
  const older = items.filter(i => i.old).map(i => of("item", i)).sort(newest);
  const questions = part === "waiting_on_you" ? d.questions.open.filter(q => !customer || q.customer === customer).map(asked) : [];
  if (part === "waiting_on_you") {
    add("agents", "Agents stopped until you answer", questions.filter(r => r.kind === "agent").sort((a, b) => a.ts - b.ts), { counted: true });
    add("people", "People", fresh, { counted: true });
  } else if (part === "to_do") {
    const known = GROUPS.map(g => g[0]), all = items.map(i => of("item", i));
    add("open", "", all.filter(r => !known.includes(r.item.group)), { counted: true });
    for (const [id, title, open] of GROUPS) add(id, title, all.filter(r => r.item.group === id), { folded: !open, counted: true });
  } else add("fresh", INBOX_PARTS.find(p => p[0] === part)[1], fresh, { counted: true });
  if (part !== "to_do") add("older", "Older than two weeks", older, { folded: true });
  add("finished", "Finished, nothing asked", questions.filter(r => r.kind === "told").sort(newest), { folded: true });
  add("closed", "Closed for you", lists.items("closed", customer).filter(i => i.part === part).map(i => of("closed", i)).sort(newest), { folded: true });
  add("mine", "Closed by you", lists.closedByMe(customer).filter(c => c.item.part === part).map(c => ({ ...of("mine", c.item, c.what), ts: c.at })).sort(newest), { folded: true });
  return { groups, count };
}

export function createInbox(ctx) {
  const { lists } = ctx, phone = matchMedia("(max-width: 820px)");
  let d = null, part = "waiting_on_you", search = "", selected = null;       // selected: { key, kind }
  const unfolded = new Set(), rowEls = new Map(), heads = new Map(), checks = new Map();
  const pending = new Set();                     // keys with a click on its way

  /* ---------- the list column ---------- */
  const filters = h("div", { class: "parts", role: "group", "aria-label": "Part of the inbox" },
    INBOX_PARTS.map(([id, name]) => h("button", { type: "button", "data-part": id, onclick: () => choosePart(id) }, name, h("span", {}))));
  const box = h("input", { type: "search", placeholder: "Search", "aria-label": "Search", oninput: () => { search = box.value; render(); } });
  const problems = h("details", { class: "problems" }), groups = h("div", { class: "groups" }), checked = h("div", { class: "checked" });
  const list = h("div", { class: "list" }, filters, h("label", { class: "find" }, box), problems, groups, checked);

  const reading = createReading(ctx, {
    back: () => closePane(),
    pending: key => pending.has(key),
    act: (row, action, more) => act(row, action, more),
    send: (row, path, body, label, done) => send(row, path, body, label, done),
    say: (message, undo) => ctx.toast(message, undo),
    dismissed: () => { selected = null; closePane(); render(); },
    redraw: () => render(),
  });
  const el = h("section", { class: "inbox", id: "view-inbox" }, h("h1", { class: "sr" }, "Inbox"), list, reading.el);

  const flat = view => view.groups.filter(g => !g.folded || unfolded.has(part + ":" + g.id)).flatMap(g => g.rows);
  const view = () => rows(d, lists, part, ctx.customer(), search);
  // the row of a key, in any part, folded or not
  function find(key) {
    for (const [p] of INBOX_PARTS) for (const g of rows(d, lists, p, ctx.customer(), "").groups) {
      const r = g.rows.find(x => x.key === key);
      if (r) return r;
    }
    return null;
  }
  function choosePart(id) {
    part = id; list.scrollTop = 0;
    const first = flat(view())[0];
    selected = first && !phone.matches ? { key: first.key, kind: first.kind, customer: first.customer } : null;
    render();
  }

  /* ---------- on a phone the item lies over the list, which stays where it was ---------- */
  if (history.state && history.state.office) history.replaceState(null, "");      // after a reload no item is open
  function openPane() {
    if (!phone.matches || el.classList.contains("open")) return;
    history.pushState({ office: "item" }, "");
    el.classList.add("open"); list.inert = true;
    reading.focus();
  }
  function shut() {
    if (!el.classList.contains("open")) return;
    el.classList.remove("open"); list.inert = false;
    const row = selected && rowEls.get(selected.key);
    if (row && row.isConnected) row.focus({ preventScroll: true });
  }
  function closePane() {
    if (!el.classList.contains("open")) return;      // only once: history.back() answers later, and twice would leave the view
    shut();
    if (history.state && history.state.office === "item") history.back();
  }
  addEventListener("popstate", () => { if (!history.state || history.state.office !== "item") shut(); });
  phone.addEventListener("change", () => { if (!phone.matches) shut(); render(); });

  function select(row, open) {
    selected = { key: row.key, kind: row.kind, customer: row.customer };
    render();
    if (open) openPane();
  }
  const paneShows = key => !el.hidden && selected && selected.key === key && (!phone.matches || el.classList.contains("open"));

  /* ---------- saving ---------- */
  // after an action: the next item (computer), or the list (phone)
  function advance(key, order) {
    if (!selected || selected.key !== key) return;
    const now = flat(view()).filter(r => r.kind !== "mine" && r.kind !== "closed"), at = order.indexOf(key);
    const next = [...order.slice(at + 1), ...order.slice(0, at).reverse()].map(k => now.find(r => r.key === k)).find(Boolean);
    selected = null;
    if (phone.matches) return closePane();
    if (next) select(next, false);
  }
  const order = () => flat(view()).map(r => r.key);
  // one click on an item. A failure always shows: at the item while it is open, else in the line under the header.
  async function act(row, action, more = {}) {
    if (pending.has(row.key)) return;
    const before = order(), visit = ctx.visits();
    pending.add(row.key); reading.failed(row.key, ""); render();
    const r = await (action === "reopen" ? lists.undo(row.item) : lists.act(row.item, action, more));
    pending.delete(row.key);
    if (r.ok) {
      if (action === "done" || action === "not_mine") reading.forgetDraft(row.item);
      if (action === "reopen") { if (selected && selected.key === row.key) selected.kind = "item"; }
      else {
        ctx.toast(more.toast || (action === "not_mine" ? "Marked as not yours" : row.item.source === "jira" ? "Done here, not changed in Jira" : "Done"),
          () => act({ ...row, kind: "mine" }, "reopen"));
        advance(row.key, before);
      }
    } else if (visit === ctx.visits()) {      // else the lists have told it already
      if (paneShows(row.key)) reading.failed(row.key, "Not saved: " + r.error);
      else ctx.failed(row.customer, `"${more.name || { done: "Done", not_mine: "Not mine", reopen: "Undo" }[action]}" was not saved for "${row.text}": ${r.error}`);
    }
    render();
  }
  // a click on a question. `done` is what to say when it worked and the question goes
  async function send(row, path, body, label, done) {
    if (pending.has(row.key)) return false;
    const before = order();
    pending.add(row.key); reading.failed(row.key, ""); render();
    const r = await ctx.post(path, body);
    if (r.ok) await ctx.tick();
    pending.delete(row.key);
    if (!r.ok) {
      const why = r.error || "Failed";
      if (paneShows(row.key)) reading.failed(row.key, why);
      else ctx.failed(row.customer, `${label} for ${row.who}: ${why}`);
    } else if (done) { reading.forgetAnswer(row.q.id); ctx.toast(done); advance(row.key, before); }
    render();
    return !!r.ok;
  }
  async function closeAll(list) {
    for (const r of list) {
      const got = await ctx.post("/api/dismiss", { id: r.q.id });
      if (!got.ok) ctx.failed(r.customer, `"Close all" did not close ${r.who}: ${got.error || "Failed"}`);
    }
    await ctx.tick();
  }

  /* ---------- drawing ---------- */
  function heading(g, open) {
    const id = part + ":" + g.id;
    let e = heads.get(id);
    if (!e) {
      const title = h("span", {}), toggle = h("button", { type: "button", class: "link" }), all = h("button", { type: "button", class: "link" }, "Close all");
      e = { box: h("div", { class: "gh" }, h("h2", {}, title), h("div", {}, all, toggle)), title, toggle, all };
      toggle.onclick = () => { if (!unfolded.delete(id)) unfolded.add(id); render(); };
      heads.set(id, e);
    }
    const foldable = ["older", "finished", "closed", "mine", "assigned", "created"].includes(g.id) && !search.trim();
    const title = g.title + (foldable || g.id === "finished" ? ` (${g.rows.length})` : "");
    if (e.title.textContent !== title) e.title.textContent = title;
    e.toggle.hidden = !foldable; e.toggle.textContent = open ? "Hide" : "Show";
    e.toggle.setAttribute("aria-expanded", String(open)); e.toggle.setAttribute("aria-label", `${open ? "Hide" : "Show"} ${g.title}`);
    e.all.hidden = g.id !== "finished"; e.all.onclick = () => closeAll(g.rows);
    return e.box;
  }
  function rowEl(r) {
    let e = rowEls.get(r.key);
    if (!e) {
      const dot = h("u", { "aria-hidden": "true" }), who = h("strong", {}), text = h("span", {}), when = h("small", {});
      const button = h("button", { type: "button", class: "row", "data-key": r.key }, dot, who, text, when);
      e = Object.assign(button, { dot, who, textEl: text, when });
      rowEls.set(r.key, e);
    }
    e.onclick = () => select(r, true);
    const set = (node, value) => { if (node.textContent !== value) node.textContent = value; };
    set(e.who, r.who); set(e.textEl, r.text); set(e.when, age(r.ts, d.now));
    e.dot.className = r.kind === "agent" ? "" : "no";
    if (selected && selected.key === r.key) e.setAttribute("aria-current", "true"); else e.removeAttribute("aria-current");
    return e;
  }
  function empty(got) {
    const customer = ctx.customer(), here = standing(d, lists, customer);
    const elsewhere = customer && part === "waiting_on_you" ? standing(d, lists, "").questions - here.questions : 0;
    let title = "All clear", more = "Nothing here needs you.";
    if (search.trim()) { if (got.groups.length) return null; title = "Nothing found"; more = "Try another word."; }
    else if (got.count) return null;
    else if (here.sure && here.older && part === "waiting_on_you") { title = "Nothing new"; more = `${here.older} older below.`; }
    else if (!here.sure) { title = here.reading ? "Still reading" : "Nothing found"; more = here.reading ? "The follow-ups are on their way." : "But not everything was checked."; }
    if (elsewhere) more += ` ${many(elsewhere, "question")} elsewhere: choose All customers.`;
    return h("div", { class: "none" }, h("b", {}, title), more);
  }
  function drawProblems() {
    const chosen = ctx.customer(), mine = d.customers.filter(c => !chosen || c.id === chosen), out = [];
    for (const c of mine) {
      let found = lists.problems(c.id);
      const data = lists.list(c.id).data, not = lists.unchecked(c.id);
      if (!found.length && data && not.length) found = [["Not everything was checked", not.join(", ") + "."]];
      out.push(...found.map(([title, text]) => [chosen ? title : `${c.name}: ${title}`, text]));
    }
    out.push(...(d.brokenCustomers || []).map(b => [`${b.id} cannot be used`, b.error]));
    problems.hidden = !out.length;
    once(problems, out, () => [h("summary", {}, out.length ? out[0][0] + (out.length > 1 ? `, and ${out.length - 1} more` : "") : ""),
      ...out.map(([title, text]) => h("p", {}, h("b", {}, title), text))]);
  }
  // one line per customer: when it was last checked, and Refresh
  function drawChecked() {
    const chosen = ctx.customer(), mine = d.customers.filter(c => !chosen || c.id === chosen);
    place(checked, mine.map(c => {
      let e = checks.get(c.id);
      if (!e) {
        const words = h("span", {}), button = h("button", { type: "button", class: "link" }, "Refresh");
        e = { box: h("div", {}, words, button), words, button };
        button.onclick = async () => {
          const visit = ctx.visits(), r = await lists.refresh(c.id);
          if (!r.ok && visit === ctx.visits()) ctx.failed(c.id, `Refresh did not start: ${r.error}`);
        };
        checks.set(c.id, e);
      }
      const l = lists.list(c.id), data = l.data;
      const words = l.running ? "Checking…" : !data ? (l.failed ? "The list was not read" : "Loading…")
        : data.checkedAt == null ? "Not checked yet" : `Checked ${dayClock(data.checkedAt)}`;
      const text = chosen ? words : `${c.name}: ${words.charAt(0).toLowerCase() + words.slice(1)}`;
      if (e.words.textContent !== text) e.words.textContent = text;
      e.button.disabled = l.running; e.button.setAttribute("aria-label", `Refresh ${c.name}`);
      return e.box;
    }));
  }
  function render() {
    if (!d) return;
    const customer = ctx.customer(), got = view(), here = standing(d, lists, customer);
    for (const b of filters.children) {
      const id = b.dataset.part, waiting = id === "waiting_on_you";
      const n = waiting ? here.text : String(rows(d, lists, id, customer, "").count);
      if (b.lastChild.textContent !== n) b.lastChild.textContent = n;
      b.setAttribute("aria-pressed", String(id === part));
      if (waiting) b.title = here.words; else b.removeAttribute("title");
    }

    // what is chosen: not another customer's; on a computer something is, as soon as there is a list
    let row = selected && !pending.has(selected.key) ? find(selected.key) : null;
    if (selected && customer && selected.customer && selected.customer !== customer) selected = null;
    if (!selected && !phone.matches && flat(got).length) { const first = flat(got)[0]; selected = { key: first.key, kind: first.kind }; row = first; }
    if (row) selected.customer = row.customer;

    const nodes = [], used = new Set();
    for (const g of got.groups) {
      const open = !g.folded || unfolded.has(part + ":" + g.id);
      if (g.title) nodes.push(heading(g, open));
      if (open) for (const r of g.rows) { used.add(r.key); nodes.push(rowEl(r)); }
    }
    const nothing = empty(got);
    if (nothing) {
      let at = groups.querySelector(".none");
      if (!at || at.textContent !== nothing.textContent) at = nothing;
      nodes.unshift(at);
    }
    place(groups, nodes);
    for (const key of rowEls.keys()) if (!used.has(key)) rowEls.delete(key);
    drawProblems(); drawChecked();

    if (!selected) { reading.clear(); if (el.classList.contains("open")) closePane(); }
    else if (!pending.has(selected.key)) {
      // gone, or closed by a check or another window while you read it
      const gone = !row || ((selected.kind === "item" && (row.kind === "closed" || row.kind === "mine")));
      if (gone) reading.gone(selected.key);
      else { selected.kind = row.kind; reading.show(row, d); }
    } else reading.busy(true);
  }

  /* ---------- keyboard ---------- */
  document.addEventListener("keydown", e => {
    if (el.hidden || !d || e.metaKey || e.ctrlKey || e.altKey) return;
    const t = e.target;
    if (t.closest && t.closest("input, textarea, select, [contenteditable], dialog")) return;
    if (e.key === "/") { e.preventDefault(); box.focus(); return; }
    const shown = flat(view()), at = shown.findIndex(r => selected && r.key === selected.key);
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && (t === document.body || list.contains(t))) {
      const next = shown[at < 0 ? 0 : at + (e.key === "ArrowDown" ? 1 : -1)];
      e.preventDefault();
      if (!next) return;
      select(next, false);
      rowEls.get(next.key).focus({ preventScroll: true });
      rowEls.get(next.key).scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && t === document.body && selected) { const r = find(selected.key); if (r) select(r, true); }
    else if (e.key.toLowerCase() === "e" && !e.repeat && selected) {
      const r = find(selected.key);
      if (r && r.kind === "item" && selected.kind === "item") { e.preventDefault(); act(r, "done"); }
    }
  });

  return {
    el,
    update(next) { d = next; render(); },
    show() { render(); },
  };
}

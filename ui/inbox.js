// The inbox: what waits on you, agents and people in one list. rows() and standing() only work things out;
// createInbox() draws. Titles, names and summaries come from other people: they go in as text only.

import { h, age, dayClock, place, once } from "./dom.js";
import { SOURCES, GROUPS, doneText } from "../followups.js";
import { createReading } from "./reading.js";
import { aboutOf, lineOf } from "./discuss.js";
import { createDrafts } from "./drafts.js";
import { guard } from "./guard.js";

const UNDO_FOR = 3600 * 1000;

// the second name is for a narrow list on a touch screen, so that the four fit
const INBOX_PARTS = [["waiting_on_you", "Waiting on you", "On you"], ["to_do", "To do", "To do"],
                     ["waiting_on_them", "Waiting on others", "On others"], ["news", "News", "News"]];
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

// the line above the list while another customer is chosen than the one whose agents wait
export function elsewhere(d, customer) {
  const waiting = d.questions.open.filter(q => q.ask && customer && q.customer !== customer);
  if (!waiting.length) return "";
  const names = new Set(waiting.map(q => (d.customers.find(c => c.id === q.customer) || {}).name || ""));
  const where = names.size === 1 && !names.has("") ? `at ${[...names][0]}` : "elsewhere";
  return `${many(waiting.length, "agent")} stopped ${where}.`;
}

// what it takes to show one open question, for a button of another view; nothing when it is not open
export function opening(d, customer, id) {
  const q = d && d.questions.open.find(x => x.id === id);
  if (!q) return undefined;
  return { selected: { key: "q:" + q.id, kind: q.ask ? "agent" : "told", customer: q.customer || "" },
           otherCustomer: !!customer && (q.customer || "") !== customer, group: q.ask ? "agents" : "finished" };
}

/* The groups of one part, in order. `count` is what the filter shows: not the older, finished or closed ones.
   While searching nothing is folded. Board lines are a text match and are not in the inbox. */
export function rows(d, lists, part, customer, search) {
  const nameOf = id => (d.customers.find(c => c.id === id) || {}).name || "";
  const words = (search || "").toLowerCase().split(/\s+/).filter(Boolean);
  const found = r => words.every(w => [r.who, r.text, r.q ? `${r.q.name} ${r.q.title}` : "", r.q ? "terminal " + r.q.address : SOURCES[r.item.source] || r.item.source, r.customerName].join(" ").toLowerCase().includes(w));
  // a discussion goes by what it is about: its session's name is cut off, and its question says little next to another one
  const asked = q => {
    const about = aboutOf(d, lists, q.address);
    const who = about ? about.who : q.name;
    return { key: "q:" + q.id, kind: q.ask ? "agent" : "told", who, first: who, text: about ? lineOf(about, q) : q.title,
             ts: q.askedAt, customer: q.customer || "", customerName: nameOf(q.customer), q, about };
  };
  // first: the name in the row. In To do, and for your own message, your name says nothing: then the source
  const of = (kind, item, what) => ({ key: `i:${item.customer}:${item.id}`, kind, who: item.author || SOURCES[item.source] || item.source,
    first: (part !== "to_do" && !item.byMe && item.author) || SOURCES[item.source] || item.source,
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
  const held = guard(), drafts = createDrafts();
  const forgets = new Map();                     // question id -> drops the half-typed answer when Undo is over
  let closing = false, dimmed = 0, unchosen = false;   // unchosen: what was asked for is closed, so nothing is picked for you
  let picked = "";                               // the key you chose or typed in: it stays in front of you when the screen folds
  let folded = false;                            // the screen folded while another view was shown
  let blurred = null;                            // the field the browser took the focus from as the screen folded

  /* ---------- what has to wait after the page moved on by itself ---------- */
  // buttons that are held back look like it
  function dim(ms) {
    clearTimeout(dimmed);
    el.classList.toggle("held", ms > 0);
    if (ms) dimmed = setTimeout(() => el.classList.remove("held"), ms);
  }
  function slide(fromElsewhere) { held.moved(fromElsewhere); dim(1000); }
  function chose() { held.chose(); dim(0); }
  const locked = () => held.locked(phone.matches), rowsHeld = () => held.rows(phone.matches);

  /* ---------- the list column ---------- */
  const filters = h("div", { class: "parts", role: "group", "aria-label": "Part of the inbox" },
    INBOX_PARTS.map(([id, name, short]) => h("button", { type: "button", "data-part": id, onclick: () => choosePart(id) },
      h("em", { class: "long" }, name), h("em", { class: "short", "aria-hidden": "true" }, short), h("span", {}))));
  const box = h("input", { type: "search", placeholder: "Search", "aria-label": "Search", oninput: () => { search = box.value; render(); } });
  const problems = h("details", { class: "problems" }), groups = h("div", { class: "groups" }), checked = h("div", { class: "checked" });
  const showAll = h("button", { type: "button", onclick: () => {
    if (rowsHeld()) return;
    ctx.hold();                                  // the list grows and this line goes: rows slide under the pointer
    ctx.choose("");
    const first = flat(view())[0];
    if (first) focusRow(first.key);              // this button is gone now
  } });
  const other = h("p", { class: "other" }, showAll);
  const list = h("div", { class: "list" }, filters, h("label", { class: "find" }, box), other, problems, groups, checked);

  const reading = createReading(ctx, {
    back: () => closePane(),
    pending: key => pending.has(key),
    seen: key => paneShows(key),
    act: (row, action, more) => act(row, action, more),
    send: (row, path, body, label, done) => send(row, path, body, label, done),
    dismiss: row => send(row, "/api/dismiss", { id: row.q.id }, "It was not closed", "Closed. Nothing was sent.",
      () => (held.quiet(400) ? false : void undismiss(row))),
    say: (message, undo) => ctx.toast(message, undo),
    dismissed: () => { slide(); selected = null; closePane(); render(); },
    changed: key => { if (paneShows(key)) slide(); },        // another prompt in the same place
    locked,
    drafts,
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
    part = id; list.scrollTop = 0; unchosen = false; picked = "";
    const first = flat(view())[0];
    selected = first && !phone.matches ? { key: first.key, kind: first.kind, customer: first.customer } : null;
    render();
  }

  /* ---------- on a phone the item lies over the list, which stays where it was ---------- */
  if (history.state && history.state.office) history.replaceState(null, "");      // after a reload no item is open
  // after Back from another view the entry of the item before is still there: a second one would need two Backs
  const entry = () => { if (!(history.state && history.state.office === "item")) history.pushState({ office: "item" }, ""); };
  // A fold is not a tap, and WebKit's Back skips an entry that a page adds without one. So a fold opens the item with
  // no entry of its own; the next tap or key adds it, once. Not one that leaves the item: that needs none.
  let owed = false;
  for (const type of ["click", "keydown"]) window.addEventListener(type, e => {
    if (!owed || el.hidden || e.key === "Escape" || e.target?.closest?.("a, .back")) return;
    owed = false; entry();
  }, true);
  function openPane({ focus = true, fold = false } = {}) {
    if (!phone.matches || el.classList.contains("open")) return;
    if (fold) owed = true; else entry();
    el.classList.add("open"); list.inert = true;
    if (!fold) reading.el.scrollTop = 0;         // opens at its top: a browser puts the place of the last one back
    reading.fit();                               // only now it has a size
    if (focus) reading.focus();
  }
  function shut() {
    if (!el.classList.contains("open")) return;
    el.classList.remove("open"); list.inert = false; owed = false;
    const row = selected && rowEls.get(selected.key);
    if (row && row.isConnected) row.focus({ preventScroll: true });
    blurred = null;                            // closed by you, which is not the fold taking the focus
  }
  function closePane() {
    if (!el.classList.contains("open")) return;      // only once: history.back() answers later, and twice would leave the view
    picked = "";
    shut();
    if (history.state && history.state.office === "item") history.back();
  }
  addEventListener("popstate", () => {
    if (history.state && history.state.office === "item") return;
    // Back from the item forgets that you chose it; a link to another view, which the browser tells the same way, does not
    if (el.classList.contains("open") && location.hash.startsWith("#inbox")) picked = "";
    shut();
  });

  /* ---------- folding and unfolding ---------- */
  // What you chose, typed in or have the focus in stays in front of you. What was only shown to you does not open.
  // A window made narrow with a mouse counts as a fold: the chosen item stays.
  // Chrome sometimes takes the focus from the pane that goes out of sight before the page hears of the new width.
  // On a phone a pane that is not open has no focus to lose, so such a loss is the fold's.
  reading.el.addEventListener("focusout", e => { blurred = phone.matches && !el.classList.contains("open") ? e.target : null; });
  function stayOpen() {
    const back = document.activeElement === document.body && blurred, at = back || document.activeElement;
    blurred = null;
    if (!selected || at === box || !(picked === selected.key || reading.el.contains(at))) return;
    openPane({ fold: true, focus: list.contains(at) });     // the focus moves only when the list, which goes behind the item, had it
    if (back) back.focus({ preventScroll: true });
  }
  // wide again: the list and the item stand side by side, and the focus stays where it is
  function unfold() {
    folded = false; blurred = null;
    if (!el.classList.contains("open")) return;
    const onBack = document.activeElement?.matches(".back");
    el.classList.remove("open"); list.inert = false; owed = false;
    if (onBack && selected) rowEls.get(selected.key)?.focus({ preventScroll: true });
  }
  // the row at the top of the list stays there, though folding changes the height of the rows
  let top = null, narrow = phone.matches;
  const offset = node => node.getBoundingClientRect().top - list.getBoundingClientRect().top;
  let width = globalThis.innerWidth;
  list.addEventListener("scroll", () => {
    if (phone.matches !== narrow || globalThis.innerWidth !== width) return;      // moved by the new width itself
    const under = filters.getBoundingClientRect().bottom, row = [...groups.children].find(n => n.getBoundingClientRect().bottom > under);
    top = row && list.scrollTop ? { row, at: offset(row) } : null;
  });
  const keepPlace = () => {
    narrow = phone.matches;
    if (!top || !top.row.isConnected) return;
    // a row that was partly above the top and is lower now stays in sight
    const under = filters.getBoundingClientRect().bottom - list.getBoundingClientRect().top;
    const at = Math.max(top.at, under - top.row.getBoundingClientRect().height / 2);
    list.scrollTop += offset(top.row) - (top.row.getBoundingClientRect().height ? at : top.at);
  };
  // another width wraps the rows anew, also without crossing the line of the phone
  addEventListener("resize", () => {
    if (globalThis.innerWidth !== width && phone.matches === narrow) keepPlace();
    width = globalThis.innerWidth;
    reading.fit();
  });

  phone.addEventListener("change", () => {
    if (!phone.matches) unfold();
    else if (el.hidden) folded = true;         // no entry for Back while it is out of sight
    else stayOpen();
    render();
    keepPlace();
  });
  for (const type of ["input", "change"]) reading.el.addEventListener(type, () => { if (selected) picked = selected.key; });

  function select(row, open) {
    unchosen = false;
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
    slide();
    const free = isFree();
    if (phone.matches) closePane();
    else if (next) select(next, false);
    if (free && next) focusRow(next.key);
  }
  // the focus is ours to move: it is in the inbox, or nowhere after a button went off
  const isFree = () => document.activeElement === document.body || el.contains(document.activeElement);
  function focusRow(key) {
    const row = rowEls.get(key);
    if (!row) return;
    row.focus({ preventScroll: true });
    row.scrollIntoView({ block: "nearest" });
  }
  // after a failure the button you pressed has the focus again; a new prompt has new buttons, so then its title
  const refocus = (pressed, key) => {
    if (document.activeElement !== document.body) return;
    if (pressed && pressed.isConnected) pressed.focus({ preventScroll: true });
    else if (paneShows(key)) reading.focusTitle();
  };
  // what you just took back is what you look at
  function showAgain(row, inPart, kind) {
    slide();
    part = inPart; unchosen = false; picked = row.key;
    selected = { key: row.key, kind, customer: row.customer };
    render();
    if (!phone.matches && isFree()) focusRow(row.key);
  }
  const order = () => flat(view()).map(r => r.key);
  // one click on an item. A failure always shows: at the item while it is open, else in the line under the header.
  async function act(row, action, more = {}) {
    if ((action === "reopen" ? held.quiet(400) : locked()) || pending.has(row.key)) return;
    const before = order(), visit = ctx.visits(), pressed = document.activeElement;
    pending.add(row.key); reading.failed(row.key, ""); render();
    const r = await (action === "reopen" ? lists.undo(row.item) : lists.act(row.item, action, more));
    pending.delete(row.key);
    if (r.ok) {
      if (action === "reopen") {
        ctx.toast("Back on the list");
        showAgain(row, row.item.part, "item");
      } else {
        ctx.toast(more.toast || (action === "not_mine" ? "Marked as not yours" : doneText(row.item.source)),
          () => (held.quiet(400) ? false : void act({ ...row, kind: "mine" }, "reopen")));
        advance(row.key, before);
      }
    } else if (visit === ctx.visits()) {      // else the lists have told it already
      if (paneShows(row.key)) reading.failed(row.key, "Not saved: " + r.error);
      else ctx.failed(row.customer, `"${more.name || { done: "Done", not_mine: "Not mine", reopen: "Undo" }[action]}" was not saved for "${row.text}": ${r.error}`);
    }
    render();
    if (!r.ok) refocus(pressed, row.key);
  }
  // a click on a question. `done` is what to say when it worked and the question goes
  async function send(row, path, body, label, done, undo) {
    // an answer goes only to the question whose button was on the screen. Show in Herdr changes nothing, so it never waits
    if ((path !== "/api/focus" && locked()) || pending.has(row.key) || (path === "/api/answer" && body.id !== row.q.id)) return false;
    const before = order(), pressed = document.activeElement;
    pending.add(row.key); reading.failed(row.key, ""); render();
    const r = await ctx.post(path, body);
    // a refused answer too: there may be another prompt by now, or no question any more
    if (r.ok || path === "/api/answer") await ctx.tick();
    pending.delete(row.key);
    if (!r.ok) {
      const why = r.error || "Failed";
      if (paneShows(row.key) && find(row.key)) reading.failed(row.key, why);
      else ctx.failed(row.customer, `${label} for ${row.who}: ${why}`);
    } else if (done) {
      // after Undo of Dismiss the half-typed answer is still wanted; it goes when that hour is over
      if (path === "/api/dismiss") forgets.set(row.q.id, setTimeout(() => reading.forgetAnswer(row.q.id), UNDO_FOR));
      else reading.forgetAnswer(row.q.id);
      ctx.toast(done, undo); advance(row.key, before);
    }
    render();
    if (!r.ok) refocus(pressed, row.key);
    return !!r.ok;
  }
  async function closeAll(list) {
    if (closing || locked() || rowsHeld()) return;
    closing = true;
    let closed = 0;
    for (const r of list) {
      const got = await ctx.post("/api/dismiss", { id: r.q.id });
      if (!got.ok) ctx.failed(r.customer, `"Close all" did not close ${r.who}: ${got.error || "Failed"}`);
      else closed++;
    }
    if (selected && list.some(r => r.key === selected.key)) { selected = null; slide(); }      // closed by you, not elsewhere
    await ctx.tick();
    closing = false;
    if (closed) ctx.toast(`${closed} closed. Nothing was sent.`);
    render();
  }
  async function undismiss(row) {
    const r = await ctx.post("/api/undismiss", { id: row.q.id });
    if (!r.ok) return ctx.failed(row.customer, `Undo did not work for ${row.who}: ${r.error || "Failed"}`);
    clearTimeout(forgets.get(row.q.id));
    await ctx.tick();
    ctx.toast("Back on the list");
    showAgain(row, "waiting_on_you", row.kind);
  }

  /* ---------- drawing ---------- */
  function heading(g, open) {
    const id = part + ":" + g.id;
    let e = heads.get(id);
    if (!e) {
      const title = h("span", {}), toggle = h("button", { type: "button", class: "link" }), all = h("button", { type: "button", class: "link all" }, "Close all");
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
      const dot = h("u", { "aria-hidden": "true" }), who = h("strong", {}), text = h("span", {}), where = h("em", {}), when = h("small", {});
      const button = h("button", { type: "button", class: "row", "data-key": r.key }, dot, who, text, where, when);
      e = Object.assign(button, { dot, who, textEl: text, where, when });
      rowEls.set(r.key, e);
    }
    e.onclick = event => {
      if (rowsHeld()) return;
      chose(); picked = r.key;
      select(r, true);
      if (event.detail === 0) reading.focusTitle();      // opened with the keyboard
    };
    const set = (node, value) => { if (node.textContent !== value) node.textContent = value; };
    set(e.who, r.first); set(e.textEl, r.text); set(e.when, age(r.ts, d.now));
    // under all customers a person's row says whose it is
    set(e.where, (r.item && !ctx.customer() && r.customerName) || ""); e.where.hidden = !e.where.textContent;
    e.dot.className = r.kind === "agent" ? "" : "no";
    if (selected && selected.key === r.key) e.setAttribute("aria-current", "true"); else e.removeAttribute("aria-current");
    return e;
  }
  // a customer whose list comes from no source but the boards: nothing there says that nothing waits
  function unconnected(id) {
    const l = lists.list(id);
    return !!(l && l.data) && l.data.sources.every(s => s.name === "boards");
  }
  function empty(got) {
    const chosen = ctx.customer(), asked = chosen ? [chosen] : d.customers.map(c => c.id);
    if (!search.trim() && !got.count && asked.length && asked.every(unconnected))
      return h("div", { class: "none" }, h("b", {}, "Only your agents"), `No source is connected for ${chosen ? lists.list(chosen).name : "your customers"}.`,
        h("p", {}, h("button", { type: "button", class: "link", onclick: () => ctx.open("settings", chosen) }, "See Settings")));
    const here = standing(d, lists, ctx.customer());
    let title = "All clear", more = "Nothing here needs you.";
    if (search.trim()) { if (got.groups.length) return null; title = "Nothing found"; more = "Try another word."; }
    else if (got.count) return null;
    else if (here.sure && here.older && part === "waiting_on_you") { title = "Nothing new"; more = `${here.older} older below.`; }
    else if (!here.sure) { title = here.reading ? "Still reading" : "Nothing found"; more = here.reading ? "The follow-ups are on their way." : "But not everything was checked."; }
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
    // one without a source is not named as checked
    const chosen = ctx.customer(), mine = d.customers.filter(c => (!chosen || c.id === chosen) && !unconnected(c.id));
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
      const unsure = waiting && !here.sure ? `, ${here.reading ? "still reading" : "not everything was checked"}` : "";
      b.setAttribute("aria-label", `${INBOX_PARTS.find(p => p[0] === id)[1]}, ${waiting ? here.n : n}${unsure}`);
    }
    const away = elsewhere(d, customer);
    other.hidden = !away;
    if (away && showAll.textContent !== `${away} Show all customers`) showAll.textContent = `${away} Show all customers`;
    // a changed draft goes an hour after its item was closed, wherever that happened
    drafts.sweep((id, item) => {
      const l = lists.list(id);
      if (!l || !l.data || l.failed) return null;
      return (l.data.later || []).includes(item) || INBOX_PARTS.some(([p]) => lists.items(p, id).some(i => i.id === item));
    });

    // what is chosen: not another customer's; on a computer something is, as soon as there is a list
    let row = selected ? find(selected.key) : null;
    if (selected && customer && selected.customer !== customer) selected = null;       // not shown any more, which is not "gone"
    if (!selected && !unchosen && !phone.matches && flat(got).length) { row = flat(got)[0]; selected = { key: row.key, kind: row.kind, customer: row.customer }; }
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
    } else {      // on its way: still the pane of the row that is marked
      if (row && !reading.shows(selected.key)) reading.show(row, d);
      reading.busy(true);
    }
  }

  /* ---------- keyboard ---------- */
  document.addEventListener("keydown", e => {
    if (el.hidden || !d || e.metaKey || e.ctrlKey || e.altKey) return;
    const t = e.target;
    // a key held down presses a button once, not again each time the button gets the focus back
    if (e.repeat && e.key === "Enter" && t.closest && t.closest("button")) return e.preventDefault();
    if (e.key === "Escape" && !e.defaultPrevented && selected && reading.el.contains(t)) {
      e.preventDefault();
      if (phone.matches) closePane(); else focusRow(selected.key);
      return;
    }
    if (t.closest && t.closest("input, textarea, select, [contenteditable], dialog")) return;
    if (e.key === "/") { e.preventDefault(); box.focus(); return; }
    const shown = flat(view()), at = shown.findIndex(r => selected && r.key === selected.key);
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && (t === document.body || list.contains(t))) {
      const next = shown[at < 0 ? 0 : at + (e.key === "ArrowDown" ? 1 : -1)];
      e.preventDefault();
      if (!next) return;
      chose(); picked = next.key;
      select(next, false);
      rowEls.get(next.key).focus({ preventScroll: true });
      rowEls.get(next.key).scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && t === document.body && selected && !rowsHeld()) {
      const r = find(selected.key);
      if (r) { e.preventDefault(); chose(); picked = r.key; select(r, true); reading.focusTitle(); }
    }
  });

  // on a phone the message is a line under the header: when it comes or goes, the buttons of an open item move
  const message = document.getElementById("toast");
  if (message) new MutationObserver(() => { if (phone.matches && !el.hidden && el.classList.contains("open")) slide(); })
    .observe(message, { attributes: true, attributeFilter: ["hidden"] });

  // For "About": the item that a discussion is about, in whatever part it is by now; false when it is not on a list
  function openItem({ customer, id }) {
    d = ctx.state() || d;
    const key = `i:${customer}:${id}`;
    for (const [p] of INBOX_PARTS) for (const g of rows(d, lists, p, customer, "").groups) {
      const row = g.rows.find(r => r.key === key && r.kind === "item");
      if (!row) continue;
      slide(true);
      if (ctx.customer() && ctx.customer() !== customer) ctx.choose("");
      box.value = search = "";
      part = p;
      unfolded.add(p + ":" + g.id);
      picked = key;
      select(row, true);
      queueMicrotask(() => { rowEls.get(key)?.scrollIntoView({ block: "nearest" }); reading.focusTitle(); });
      return true;
    }
    return false;
  }

  // For a button of another view ("Answer in Inbox"): shows exactly this question, or nothing at all and says false.
  // Its buttons were never seen and a double click lands on them, so everything waits the full second.
  function openQuestion(id) {
    d = ctx.state() || d;                        // the inbox is not updated while another view is shown
    const found = opening(d, ctx.customer(), id);
    slide(true);
    if (!found) {
      shut();                                    // an item left open on a phone is not what was asked for
      selected = null; unchosen = true;
      render();
      return false;
    }
    unchosen = false;
    if (found.otherCustomer) ctx.choose("");
    box.value = search = "";
    part = "waiting_on_you";
    unfolded.add(part + ":" + found.group);
    selected = { ...found.selected };
    picked = selected.key;
    render();
    openPane();
    // after the caller has shown the inbox, when it had not yet
    queueMicrotask(() => { rowEls.get(found.selected.key)?.scrollIntoView({ block: "nearest" }); reading.focusTitle(); });
    return true;
  }

  return {
    el,
    openQuestion, openItem,
    update(next) { d = next; render(); },
    show() {
      render();
      if (folded) { folded = false; stayOpen(); }
    },
    // the question you look at; on a phone only when it is open
    question: () => (selected && selected.key.startsWith("q:") && (!phone.matches || el.classList.contains("open")) ? selected.key.slice(2) : ""),
    // half an answer to a question that can still be answered, or a search
    typed: () => !!search.trim() || reading.typed(id => forgets.has(id) || paneShows("q:" + id) || !!ctx.state()?.questions.open.some(q => q.id === id)),
    keep: () => reading.keepAnswers(),
  };
}

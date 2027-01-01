// Work: today in figures, your sessions, the tickets of the last 7 days, a new session, and history.
// ticketGroups() and sessionRows() only work things out; createWork() draws. Names, titles and reports come from
// other people and from terminals: they go in as text only.

import { h, age, midnight, once, place } from "./dom.js";
import { forCustomer } from "../followups.js";
import { dimmer } from "./guard.js";
import { createSender, sessionKey } from "./send.js";
import { createHistory, createReader, limitLine, money, reason, titleOf, where } from "./history.js";

const DAY = 86400, SHOWN = 30;           // of one group of tickets
const SHELLS = ["sh", "bash", "zsh", "fish"];
const GROUPS = [["failed", "Failed or blocked"], ["progress", "In progress"], ["briefed", "Briefed"],
                ["passed", "Passed", true], ["quiet", "Quiet, no status", true]];
const bad = r => r.status === "fail" || r.status === "blocked";
// a folder filter: a repo's own, or a session's working folder, which may hold several repos
const inFolder = (path, folder) => !folder || path === folder || path.startsWith(folder + "/") || folder.startsWith(path + "/");

/* The tickets by where they stand: a ticket's newest report decides, as on the old board. Without a Status line it is
   in progress only while the ticket still moves; with nothing but a brief it is briefed for that long. `earlier` are the
   other reports that still say fail or blocked: they are noted on the line and do not move the ticket. */
export function ticketGroups(d, repo) {
  const found = new Map(GROUPS.map(([id]) => [id, []]));
  for (const ws of d.workspaces.filter(w => inFolder(w.path, repo))) for (const t of ws.tickets) {
    const last = t.reports.length ? t.reports.reduce((a, b) => (b.mtime > a.mtime ? b : a)) : null;
    const earlier = Object.values(Object.fromEntries(t.reports.map(r => [r.file, r]))).filter(r => bad(r) && r.file !== last.file)
      .sort((a, b) => b.mtime - a.mtime);
    const moving = d.now - t.mtime < DAY, onlyBrief = t.reports.every(r => r.file === "brief.md");
    const id = last && bad(last) ? "failed" : last && last.status === "pass" ? "passed" : !moving ? "quiet" : onlyBrief ? "briefed" : "progress";
    const rounds = Math.max(0, ...t.reports.map(r => r.round || 0));
    found.get(id).push({ key: ws.path + "|" + t.id, ws, t, last, earlier, rounds: rounds >= 4 && moving ? rounds : 0 });
  }
  return GROUPS.map(([id, title, folded]) => ({ id, title, folded: !!folded, rows: found.get(id).sort((a, b) => b.t.mtime - a.t.mtime) }))
    .filter(g => g.rows.length);
}

// tickets whose newest report is a pass that was written today
export function passedToday(d) {
  const start = midnight(new Date(d.now * 1000)) / 1000;
  const done = ticketGroups(d, "").find(g => g.id === "passed");
  return done ? done.rows.filter(r => r.last.mtime >= start).length : 0;
}

/* Your sessions, the ones that need you first. keyOf: which session a terminal holds. */
export function sessionRows(d, keyOf = sessionKey) {
  const open = new Map(d.questions.open.map(q => [q.address, q]));
  const stuck = new Map((d.stuck || []).map(x => [x.address, x.minutes]));
  const order = ["need", "working", "told", "idle"];
  return (d.terminals || []).filter(t => !SHELLS.includes(t.agent)).map(t => {
    const q = open.get(t.address), need = q && q.ask;
    const state = t.status === "blocked" ? "need" : t.status === "working" ? "working" : need ? "need" : q ? "told" : "idle";
    const says = t.status === "blocked" ? "stopped on a prompt" : t.status === "working" ? "working" : need ? "waits for your reply" : q ? "finished, nothing asked" : (t.status || "idle");
    return { key: keyOf(t), address: t.address, label: t.name || t.where || t.address, parent: t.parent, agent: t.agent, cwd: t.cwd, customer: t.customer || "",
             state, says, stopped: t.status === "blocked" || t.status === "error", minutes: stuck.get(t.address) || 0, repos: t.cwd ? d.workspaces.filter(ws => inFolder(ws.path, t.cwd)) : [] };
  }).sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state));
}

/* The lines to draw. rows: the sessions now; known: key -> { row, open, text } of the lines there were; before: their order.
   While a panel is open nothing moves: new sessions come at the end and ended ones stay in their place, so that a button
   never slides under the pointer. A line with a half-typed text stays when its session ended. */
export function sessionLines(rows, known, before, customer) {
  const mine = s => !customer || s.row.customer === customer;
  const frozen = [...known.values()].some(s => s.open && mine(s));
  const present = new Set(rows.map(r => r.key));
  const ended = [...known].filter(([key, s]) => !present.has(key) && mine(s) && (frozen || s.text)).map(([, s]) => ({ ...s.row, gone: true }));
  const lines = [...rows, ...ended];
  if (!frozen) return lines;
  const at = r => { const i = before.indexOf(r.key); return i < 0 ? before.length : i; };
  return lines.sort((a, b) => at(a) - at(b));
}

const set = (node, value) => { if (node.textContent !== value) node.textContent = value; };
const button = (label, cls, onclick) => h("button", { type: "button", class: "b" + (cls ? " " + cls : ""), onclick }, label);
const heading = (title, ...more) => h("div", { class: "title" }, h("h2", {}, title), ...more);
// a node that moves loses the focus: give it back
function keepFocus(move) {
  const had = document.activeElement;
  move();
  if (had && had !== document.activeElement && had.isConnected) had.focus({ preventScroll: true });
}
const kept = (map, key, make) => { if (!map.has(key)) map.set(key, make()); return map.get(key); };

export function createWork(ctx) {
  let all = null, d = null, filter = "", filterName = "";      // all: everyone's state; d: the chosen customer's
  const keyOf = ctx.sessions.of;
  const sender = createSender(ctx.post, () => (all && all.terminals) || [], undefined, { keyOf, held: () => dim() });
  const reader = createReader(ctx, sender), history = createHistory(ctx);
  const visible = node => !!node.offsetParent;

  /* ---------- today in figures ---------- */
  const passed = h("b", {}), failed = h("b", {}), spent = h("b", {}), spentWords = h("span", { class: "mid" }), limits = h("div", { class: "limits mid" });
  const failedBox = h("button", { type: "button", onclick: showFailed }, failed, h("span", { class: "mid" }, "failed"));
  const figures = h("div", { class: "figures" }, h("div", {}, passed, h("span", { class: "mid" }, "passed today")), failedBox,
    h("div", { title: "What the sessions would cost at API prices. On a subscription you do not pay this." }, spent, spentWords));
  let failures = 0;

  function drawFigures() {
    set(passed, String(passedToday(d)));
    failures = ticketGroups(d, "").find(g => g.id === "failed")?.rows.length || 0;
    set(failed, String(failures)); failed.className = failures ? "red" : "";
    failedBox.setAttribute("aria-disabled", String(!failures));
    failedBox.setAttribute("aria-label", failures ? `${failures} failed or blocked: show them` : "Nothing failed or blocked");
    const cost = d.cost && d.cost.today != null ? d.cost : null;
    set(spent, cost ? money(cost.today) : "–");
    set(spentWords, cost ? `today · ${money(cost.week || 0)} in 7 days${cost.mainOnly ? " · main sessions only" : ""}` : "spent today");
    // the header has no room for the limits on a phone: they are here
    const u = d.usage || {}, windows = u.windows || [];
    once(limits, [windows, u.note], () => [...windows.map(w => h("p", {}, limitLine(w))), u.note ? h("p", {}, u.note) : null].filter(Boolean));
  }
  // the page moves to a place further down, under the pointer: then it holds
  function jumpTo(node) {
    const at = el.scrollTop;
    node.scrollIntoView({ block: "start" });
    if (el.scrollTop !== at) ctx.hold();
  }
  function showFailed() {
    if (!failures) return;
    filter = "";
    drawTickets();
    jumpTo(heads.get("failed").box);
  }

  /* ---------- your sessions ---------- */
  const sessions = new Map();                  // sessionKey -> its line and panel, kept so that what you typed stays
  let order = [];                              // the keys as the lines were last drawn
  const sessionCount = h("small", { class: "mid" }), sessionList = h("div", {}), noSessions = h("p", { class: "mid" });
  // the sessions that do nothing are folded away, with their number. On a narrow window so are the working ones: there
  // only those that wait for you, are stopped or are long on one turn are open to see.
  const narrow = matchMedia("(max-width: 820px)");
  const loud = row => row.state === "need" || row.stopped || !!row.minutes;
  const foldable = row => !row.gone && (narrow.matches ? !loud(row) : row.state === "idle");
  narrow.addEventListener("change", () => { if (d) { under = new Map(); drawSessions(); } });
  let under = new Map(), idleOpen = false;      // key -> it stood below the fold when last drawn
  const idleWords = h("h3", {}), idleToggle = h("button", { type: "button", class: "link", onclick: () => {
    idleOpen = !idleOpen;
    if (!idleOpen && !narrow.matches) for (const [key, below] of under) if (below && sessions.has(key)) sessions.get(key).open = false;
    drawSessions();
  } });
  const idleHead = h("div", { class: "group fold" }, idleWords, idleToggle);

  function session(key, address) {
    const dot = h("u", { "aria-hidden": "true" }), name = h("strong", {}), says = h("span", {}), long = h("span", { class: "red" }), meta = h("small", {});
    const line = h("button", { type: "button", class: "session", "aria-expanded": "false" }, dot, name, h("span", { class: "says" }, says, long), meta);
    const info = h("p", { class: "mid" }), area = h("textarea", {}), label = h("label", {}, h("span", {}), area);
    const why = h("p", { class: "mid" }), answer = button("Answer in Inbox", "main", () => {
      if (sender.quiet()) return;                // it can take the place of Send while you click
      const q = all.questions.open.find(x => x.address === address && x.kind === "blocked");
      ctx.open("inbox", q ? q.id : "closed");
    });
    const send = button("Send", "main"), look = button("Show output"), esc = button("Interrupt (Esc)"), end = button("End session"),
      mute = button("", "soft"), tickets = button("Show its tickets"), copy = button("Copy text"), note = h("p", { role: "status" });
    const out = h("pre", { class: "screen", hidden: "" });
    esc.title = "Presses Esc in this session, which stops what it is doing.";
    end.title = "Ends this session's program. Its terminal closes.";
    mute.title = "No pushes for this session until you unmute it or it ends.";
    const panel = h("div", { class: "panel", hidden: "" }, info, why, label, h("div", { class: "do" }, send, copy, answer, look, esc, end, mute, tickets), note, out);
    const s = { el: h("div", {}, line, panel), line, panel, dot, name, says, long, meta, info, area, label, why, answer, send, look, esc, end, mute, tickets, copy, note, out,
                open: false, sending: false, row: null, shape: "", get text() { return area.value; } };
    // one panel is open at a time; what was typed in another stays there
    line.onclick = () => {
      const open = !s.open, at = line.getBoundingClientRect().top, others = [...sessions.values()].filter(x => x !== s && x.open);
      for (const x of others) x.open = false;
      s.open = open;
      drawSessions();
      // a panel above closed: the page follows, so that the line stays under the pointer. Where it cannot, it holds.
      if (others.length) el.scrollTop += line.getBoundingClientRect().top - at;
      if (Math.abs(line.getBoundingClientRect().top - at) > 2) ctx.hold();
    };
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(area.value); note.className = "good"; note.textContent = "Copied."; }
      catch (e) { area.focus(); area.select(); note.className = "err"; note.textContent = "Not copied. Select the text and copy it yourself."; }
    };
    area.oninput = () => drawSession(s);
    // the answer to a click shows at the session; a failure also in the line under the header when the session is out of sight
    const tell = (r, good, what) => {
      const error = r.error || "Failed";
      note.className = r.ok ? "good" : "err"; note.textContent = r.ok ? good : error;
      if (!r.ok && !visible(note)) ctx.failed(s.row.customer, `${what}: ${error}`);
    };
    const named = () => `${s.row.label} (${address})`;
    // every click that sends goes through sender.send, which holds it back after another one
    const click = async (path, body, good, what) => {
      const r = await sender.send(path, body, key);
      if (r) tell(r, good, what);
      return r;
    };
    send.onclick = async () => {
      if (sender.quiet()) return;
      const text = area.value, what = `The message to ${named()} was not sent`;
      s.sending = true; note.textContent = ""; drawSession(s);
      const r = await sender.send("/api/message", { address, text }, key);
      s.sending = false;
      if (r.ok && area.value === text) area.value = "";
      tell(r, "Sent.", what); drawSession(s);
      // the button was off while it sent, so the focus fell to the page
      if (document.activeElement === document.body && s.open) send.focus({ preventScroll: true });
    };
    look.onclick = async () => {
      // the box has its full height at once, so nothing moves under the pointer when the text arrives
      if (out.hidden) out.textContent = "Reading…";
      out.hidden = false;
      const at = el.scrollTop;
      out.scrollIntoView({ block: "nearest" });
      if (el.scrollTop !== at) ctx.hold();
      let text = null;
      try { const r = await ctx.get("/api/screen?address=" + encodeURIComponent(address)); text = r.ok ? (await r.json()).text : null; } catch (e) {}
      out.textContent = text == null ? "Could not read this terminal." : (text || "(screen is empty)"); out.scrollTop = out.scrollHeight;
      out.classList.toggle("scrolls", out.scrollHeight > out.clientHeight);     // only then it keeps a swipe to itself
    };
    esc.onclick = () => click("/api/control", { address, action: "interrupt" }, "Esc pressed.", `Esc did not reach ${named()}`);
    end.onclick = async () => {
      const what = `${named()} was not ended`;
      if (sender.quiet() || !confirm(`End the session ${named()}? What it has not saved or committed is lost.`)) return;
      const r = await click("/api/control", { address, action: "end" }, "Done.", what);
      if (r && r.ok) { ctx.toast(`Ended ${s.row.label}`); ctx.tick(); }
    };
    mute.onclick = async () => {
      const on = mute.dataset.on === "1", what = `Mute was not saved for ${named()}`;
      const r = await sender.send("/api/mute", { address, on }, key);
      if (r && r.ok) { note.textContent = ""; ctx.tick(); } else if (r) tell(r, "", what);
    };
    tickets.onclick = () => {
      filter = filter === s.row.cwd ? "" : s.row.cwd; filterName = s.row.label;
      drawTickets();
      if (filter) jumpTo(ticketSection);
    };
    return s;
  }

  function drawSession(s) {
    const row = s.row, gone = row.gone;
    const target = !gone && d.targets.find(t => t.address === row.address);
    const blocked = !!target && target.status === "blocked";
    const stopped = blocked || (!!target && target.status === "error");      // Esc could answer a prompt: only the Inbox sends it
    s.dot.className = gone ? "" : row.state === "need" ? "bad" : row.state === "working" ? "go" : "";
    set(s.name, row.label);
    set(s.says, gone ? (all.herdrError ? "not reachable" : "ended") : row.says);
    s.says.className = row.state === "need" && !gone ? "red" : "";
    set(s.long, !gone && row.minutes ? `${row.says === "working" ? "" : " · "}working ${row.minutes} min on one turn` : "");
    s.says.hidden = !gone && !!row.minutes && row.says === "working";
    set(s.meta, row.parent ? "started by " + row.parent : "");
    s.line.setAttribute("aria-expanded", String(s.open));
    s.panel.hidden = !s.open;
    set(s.info, [row.agent, `terminal ${row.address}`, row.repos.length ? "in " + row.repos.map(where).join(", ") : ""].filter(Boolean).join(" · "));
    const why = gone ? (all.herdrError ? "Herdr is not reachable just now." : "This session has ended.") + (s.area.value ? " What you typed is still here." : "")
      : blocked ? "It is stopped on a prompt: answer that first. A message typed into a prompt could choose something by accident."
        : !target ? (all.mode.herdr ? "This session cannot be reached from here." : "Without Herdr this page lists the session; it cannot type into it or end it.") : "";
    set(s.why, why); s.why.hidden = !why;
    const write = !!target && !blocked;
    // an open panel that changes shape moves the buttons below it: hold them for a moment
    const shape = s.open ? `${write} ${stopped} ${!!gone}` : "";
    if (s.shape && shape && s.shape !== shape) sender.moved();
    s.shape = shape;
    set(s.label.firstChild, gone ? "What you typed for this session" : `Message to ${row.label} (${row.address}). It is typed into this session and sent with Enter.`);
    s.area.setAttribute("aria-label", `Message to ${row.label}`);
    s.label.hidden = !(write || (gone && s.area.value));
    s.send.hidden = !write; s.send.disabled = s.sending;
    s.copy.hidden = !(gone && s.area.value);
    s.answer.hidden = !stopped;
    s.look.hidden = s.end.hidden = s.mute.hidden = !target;
    s.esc.hidden = !target || stopped;
    if (target) { set(s.mute, target.muted ? "Unmute pushes" : "Mute pushes"); s.mute.dataset.on = target.muted ? "" : "1"; }
    s.tickets.hidden = gone || !row.repos.length;
    set(s.tickets, filter === row.cwd ? "Show all tickets" : "Show its tickets");
  }

  function drawSessions() {
    const rows = sessionLines(sessionRows(d, keyOf), sessions, order, ctx.customer());
    const drawnKeys = new Set(rows.map(r => r.key)), everywhere = new Set((all.terminals || []).map(keyOf));
    for (const key of sessions.keys()) if (!everywhere.has(key) && !drawnKeys.has(key) && !sessions.get(key).text) sessions.delete(key);
    const nodes = rows.map(row => { const s = kept(sessions, row.key, () => session(row.key, row.address)); s.row = row; return s; });
    // while a panel is open no line crosses the fold, also when what it does changes
    const frozen = nodes.some(s => s.open);
    const was = under;
    under = new Map(nodes.map(s => {
      // behind a closed fold nobody sees it: one that needs you comes out, also while a panel is open
      const held = frozen && was.has(s.row.key) && !(narrow.matches && !idleOpen && loud(s.row));
      const low = held ? was.get(s.row.key) : foldable(s.row) && !s.text && !s.open;
      return [s.row.key, low && (!narrow.matches || idleOpen || !(s.open || s.text))];
    }));
    const above = nodes.filter(s => !under.get(s.row.key)), below = nodes.filter(s => under.get(s.row.key));
    // what comes out of the fold goes to the end, so that nothing above it moves
    if (frozen) above.sort((a, b) => !!was.get(a.row.key) - !!was.get(b.row.key));
    order = [...above, ...below].map(s => s.row.key);
    const working = below.filter(s => s.row.state === "working").length, idle = below.length - working;
    set(idleWords, [working ? `${working} working` : "", idle ? `${idle} idle` : ""].filter(Boolean).join(", "));
    set(idleToggle, idleOpen ? "Hide" : "Show");
    idleToggle.setAttribute("aria-expanded", String(idleOpen)); idleToggle.setAttribute("aria-label", `${idleOpen ? "Hide" : "Show"} the ${working ? "working and idle" : "idle"} sessions`);
    keepFocus(() => place(sessionList, [...above.map(s => s.el), ...(below.length ? [idleHead] : []), ...(idleOpen ? below.map(s => s.el) : [])]));
    nodes.forEach(drawSession);
    set(sessionCount, String(rows.filter(r => !r.gone).length));
    noSessions.hidden = !!rows.length;
    set(noSessions, d.terminals && d.terminals.length ? "No agent sessions." : "No sessions known. With Herdr this lists its agent terminals.");
  }

  // for a button of another view: opens the panel of this session; false when it is not there
  function openSession(address) {
    const s = [...sessions.values()].find(x => order.includes(x.row.key) && !x.row.gone && x.row.address === address);
    if (!s) return false;
    for (const x of sessions.values()) x.open = x === s;
    if (under.get(s.row.key)) idleOpen = true;
    drawSessions();
    s.line.scrollIntoView({ block: "start" });
    s.line.focus({ preventScroll: true });
    return true;
  }

  // for "About" at a discussion: opens the ticket's reader; false when it is not there
  function openTicket({ ws, id }) {
    const at = ctx.state().workspaces.find(x => x.path === ws), t = at?.tickets.find(x => x.id === id);
    if (t) reader.open(at, t);
    return !!t;
  }

  /* ---------- tickets ---------- */
  const select = h("select", { "aria-label": "Repo", onchange: () => { filter = select.value; drawTickets(); } });
  const ticketList = h("div", {}), noTickets = h("p", { class: "mid" }, "No tickets in the last 7 days.");
  const boards = h("details", { class: "boards" });
  const unfolded = new Set(), ticketEls = new Map(), heads = new Map();

  function ticketEl(r) {
    const e = kept(ticketEls, r.key, () => {
      const dot = h("u", { "aria-hidden": "true" }), id = h("b", {}), title = h("span", { class: "ttl" }), who = h("span", { class: "who" }), when = h("small", {});
      return Object.assign(h("button", { type: "button", class: "ticket", "data-key": r.key }, dot, id, title, who, when), { dot, id_: id, ttl: title, who, when });
    });
    e.onclick = () => reader.open(r.ws, r.t);
    const failed = r.group === "failed";
    e.dot.className = failed ? "bad" : r.group === "progress" ? "go" : "";
    set(e.id_, r.t.id);
    set(e.ttl, titleOf(r.t));
    const report = r.last;
    const why = report ? reason(report.why) : "";
    const says = report ? `${report.agent}${report.round > 1 ? " r" + report.round : ""}: ${report.status || "writing"}${failed && why ? ": " + why : ""}` : "no report yet";
    const note = r.earlier.length ? r.earlier.map(x => `${x.agent} ${x.status === "fail" ? "failed" : "is blocked"}`).join(" and ") + " earlier" : "";
    const rest = [note, where(r.ws)].filter(Boolean).join(" · ");
    once(e.who, [says, rest, r.rounds, failed], () => [
      r.rounds ? h("strong", { class: "red" }, `round ${r.rounds} · `) : null,
      h("span", { class: failed ? "says red" : "says" }, says), h("span", { class: "rest" }, ` · ${rest}`)].filter(Boolean));
    e.who.classList.toggle("loud", !!(failed || note || r.rounds));
    e.title = [titleOf(r.t), says, rest].filter(Boolean).join(" · ");
    // one time per line: of a failed ticket that of the failure
    set(e.when, [r.t.cost >= 0.5 ? "~$" + Math.round(r.t.cost) : "", age(failed ? report.mtime : r.t.mtime, d.now)].filter(Boolean).join(" · "));
    return e;
  }

  function groupHead(g, open) {
    const e = kept(heads, g.id, () => {
      const title = h("span", {}), toggle = h("button", { type: "button", class: "link" });
      toggle.onclick = () => { if (!unfolded.delete(g.id)) unfolded.add(g.id); drawTickets(); };
      return { box: h("div", { class: "group" }, h("h3", {}, title), toggle), title, toggle };
    });
    set(e.title, `${g.title} (${g.rows.length})`);
    e.toggle.hidden = !g.folded; set(e.toggle, open ? "Hide" : "Show");
    e.toggle.setAttribute("aria-expanded", String(open)); e.toggle.setAttribute("aria-label", `${open ? "Hide" : "Show"} ${g.title}`);
    return e.box;
  }

  // a long group shows its first tickets; the rest is one click away
  function moreOf(g, whole) {
    const id = g.id + ":more", e = kept(heads, id, () => {
      const toggle = h("button", { type: "button", class: "link" });
      toggle.onclick = () => {
        ctx.hold();                          // tickets come to lie under the pointer
        if (!unfolded.delete(id)) unfolded.add(id);
        drawTickets();
      };
      return { box: h("div", { class: "more" }, toggle), toggle };
    });
    set(e.toggle, whole ? "Show fewer" : `Show ${g.rows.length - SHOWN} more`);
    e.toggle.setAttribute("aria-expanded", String(whole)); e.toggle.setAttribute("aria-label", `${e.toggle.textContent}: ${g.title}`);
    return e.box;
  }

  function drawTickets() {
    if (filter && !d.workspaces.some(ws => inFolder(ws.path, filter))) filter = "";
    const spaces = d.workspaces.filter(ws => ws.tickets.length);
    const options = [["", `All repos (${spaces.reduce((n, ws) => n + ws.tickets.length, 0)})`], ...spaces.map(ws => [ws.path, `${where(ws)} (${ws.tickets.length})`])];
    if (filter && !options.some(o => o[0] === filter)) options.push([filter, `Folder of ${filterName}`]);
    once(select, options, () => options.map(([value, text]) => h("option", { value }, text)));
    if (select.value !== filter) select.value = filter;
    select.hidden = spaces.length < 2 && !filter;
    const nodes = [], used = new Set(), groups = ticketGroups(d, filter);
    for (const g of groups) {
      const open = !g.folded || unfolded.has(g.id);
      nodes.push(groupHead(g, open));
      if (!open) continue;
      const whole = unfolded.has(g.id + ":more");
      for (const r of whole ? g.rows : g.rows.slice(0, SHOWN)) { used.add(r.key); nodes.push(ticketEl({ ...r, group: g.id })); }
      if (g.rows.length > SHOWN) nodes.push(moreOf(g, whole));
    }
    keepFocus(() => place(ticketList, nodes));
    for (const key of ticketEls.keys()) if (!used.has(key)) ticketEls.delete(key);
    noTickets.hidden = !!groups.length;
  }

  // board lines that mention you: a text match without a date or a person, so folded and not counted
  function drawBoards() {
    const lines = d.workspaces.flatMap(ws => ws.needs.map(n => [n.text, `${where(ws)} · board section "${n.section}"`]));
    boards.hidden = !lines.length;
    once(boards, lines, () => [h("summary", {}, `From the boards (${lines.length})`),
      h("p", { class: "mid" }, "Board lines that mention waiting on you, a hold or ready to merge. A text match, so check the board itself. Not counted."),
      ...lines.map(([text, src]) => h("div", { class: "board" }, h("p", {}, text), h("p", { class: "mid" }, src)))]);
  }

  /* ---------- a new session ---------- */
  // What you chose and typed, per choice of customer: it never stands ready for another customer's repo.
  const forms = new Map();
  let form = null, visit = 0;
  const repo = h("select", { "aria-label": "Repo for the new session" }), task = h("textarea", { placeholder: "The task for a new session. It becomes its first prompt.", "aria-label": "Task" });
  const go = button("Start session", "main"), keep = button("Save as template"), said = h("p", { role: "status" }), how = h("p", { class: "mid" });
  const chips = h("div", { class: "templates" });
  keep.title = "Keeps this task under a name, for one-tap reuse. Saved to config.json.";
  const startSection = h("section", { class: "start" }, heading("Start a new session"), how, h("div", { class: "form" }, chips, repo, task, h("div", { class: "do" }, go, keep), said));

  // The answer shows while the same repo is still chosen; after that only a failure does, under the header.
  function click(customer, what) {
    const at = visit, chosen = repo.value, from = form, same = () => at === visit && repo.value === chosen;
    said.textContent = "";
    return { from, answer(r, good) {
      const error = r.error || "Failed";
      if (!r.ok && (at !== visit || !visible(said))) ctx.failed(customer || from.id, `${what}: ${error}`);
      if (at === visit && (same() || !r.ok)) { said.className = r.ok ? "good" : "err"; said.textContent = r.ok ? good : same() ? error : `${what}: ${error}`; }
    } };
  }
  go.onclick = async () => {
    if (sender.quiet()) return;
    if (!repo.value) { said.className = "err"; said.textContent = "Pick a repo first."; return; }
    const text = task.value, ws = d.workspaces.find(w => w.path === repo.value) || {}, chosen = repo.value;
    const c = click(ws.customer, `The new session in ${ws.repo} was not started`), mine = c.from;
    mine.starting = true; startButtons();
    const r = await sender.send("/api/start", { ws: repo.value, task: text });
    mine.starting = false; startButtons();
    if (!r) return;
    c.answer(r, "Started. It appears in the office in a moment.");
    if (r.ok) { ctx.prefs.set("repo." + mine.id, chosen); if (mine.task === text) mine.task = ""; if (mine === form && task.value === text) task.value = ""; }
  };
  repo.onchange = () => { said.textContent = ""; form.noRepo = false; startButtons(); };
  keep.onclick = async () => {
    const name = !sender.quiet() && task.value.trim() && prompt("A short name for this template:");
    if (!name) return;
    const c = click("", `The template "${name}" was not saved`);
    const r = await sender.send("/api/templates", { templates: [...(all.templates || []).filter(t => t.name !== name), { name, task: task.value }] });
    if (!r) return;
    c.answer(r, "Template saved."); if (r.ok) ctx.tick();
  };
  function startButtons() {
    go.disabled = !!(form.starting || form.noRepo);
    if (form.noRepo) { said.className = "err"; said.textContent = "The repo you chose is gone. Pick another one."; }
  }

  function drawStart() {
    const id = d.only ? d.only.id : "", switched = !form || form.id !== id;
    if (switched) {
      if (form) Object.assign(form, { ws: repo.value, task: task.value });
      form = kept(forms, id, () => ({ id, ws: "", task: "" })); visit++;
      task.value = form.task; said.textContent = "";
    }
    startSection.hidden = !d.canStart;
    once(chips, d.templates || [], () => (d.templates || []).map(t => {
      const use = h("button", { type: "button", class: "b", title: t.task, onclick: () => { task.value = t.task; task.focus(); } }, t.name);
      const drop = h("button", { type: "button", class: "b soft", title: `Remove the template "${t.name}"`, "aria-label": `Remove the template ${t.name}`, onclick: async () => {
        if (sender.quiet() || !confirm(`Remove the template "${t.name}"?`)) return;
        const r = await sender.send("/api/templates", { templates: (all.templates || []).filter(x => x.name !== t.name) });
        if (!r) return;
        if (!r.ok) ctx.failed("", `The template "${t.name}" was not removed: ${r.error || "Failed"}`);
        ctx.tick();
      } }, "×");
      return h("span", {}, use, drop);
    }));
    set(how, `Runs "${d.startWith}" in a new Herdr terminal in the repo you pick, with your task as its first prompt.`);
    const repos = d.workspaces.map(ws => [ws.path, where(ws)]), sig = JSON.stringify(repos);
    if (switched || repo.dataset.sig !== sig) {
      // Nothing is chosen for you but the repo of the last start. A repo that is gone while you typed for it leaves the
      // choice empty.
      const want = switched ? form.ws : repo.value, last = ctx.prefs.get("repo." + id, ""), has = value => repos.some(r => r[0] === value);
      repo.replaceChildren(...[["", "Choose a repo"], ...repos].map(([value, text]) => h("option", { value }, text))); repo.dataset.sig = sig;
      const there = !!want && has(want);
      form.noRepo = !there && !!task.value && !!d.customers.length && !!(want || form.noRepo);
      repo.value = there ? want : !want && !form.noRepo && has(last) ? last : "";
    }
    startButtons();
  }

  const ticketSection = h("section", { class: "tickets" }, heading("Tickets, last 7 days", select), noTickets, ticketList, boards);
  const el = h("section", { class: "work", id: "view-work" }, h("div", { class: "wrap" }, h("h1", { class: "sr" }, "Work"), figures, limits,
    h("section", {}, heading("Sessions", sessionCount), noSessions, sessionList), ticketSection, startSection, history.el, reader.el));
  const dim = dimmer(el);

  return {
    el,
    openSession, openTicket,
    update(next) {
      all = next;
      const customer = all.customers.find(c => c.id === ctx.customer());
      d = customer ? forCustomer(all, customer) : all;
      drawFigures(); drawSessions(); drawTickets(); drawBoards(); drawStart(); history.update(d); reader.update();
    },
    show() {},
    // a message or a task that is not sent
    typed: () => !!task.value.trim() || [...forms.values()].some(f => f !== form && f.task.trim()) || [...sessions.values()].some(s => s.text.trim()) || reader.typed(),
  };
}

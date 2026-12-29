// Work: today in figures, your sessions, the tickets of the last 7 days, a new session, and history.
// ticketGroups() and sessionRows() only work things out; createWork() draws. Names, titles and reports come from
// other people and from terminals: they go in as text only.

import { h, age, ago, midnight, once, place } from "./dom.js";
import { forCustomer } from "../followups.js";
import { standing } from "./inbox.js";
import { createHistory, createReader, limitLine, money, titleOf, where } from "./history.js";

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

/* Your sessions, the ones that need you first. */
export function sessionRows(d) {
  const open = new Map(d.questions.open.map(q => [q.address, q]));
  const stuck = new Map((d.stuck || []).map(x => [x.address, x.minutes]));
  const order = ["need", "working", "told", "idle"];
  return (d.terminals || []).filter(t => !SHELLS.includes(t.agent)).map(t => {
    const q = open.get(t.address), need = q && q.ask;
    const state = t.status === "blocked" ? "need" : t.status === "working" ? "working" : need ? "need" : q ? "told" : "idle";
    const says = t.status === "blocked" ? "stopped on a prompt" : t.status === "working" ? "working" : need ? "waits for your reply" : q ? "finished, nothing asked" : (t.status || "idle");
    return { address: t.address, label: t.name || t.where || t.address, parent: t.parent, agent: t.agent, cwd: t.cwd, customer: t.customer || "",
             state, says, minutes: stuck.get(t.address) || 0, repos: t.cwd ? d.workspaces.filter(ws => inFolder(ws.path, t.cwd)) : [] };
  }).sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state));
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
  const reader = createReader(ctx), history = createHistory(ctx, reader);
  const visible = node => !!node.offsetParent;

  /* ---------- today in figures ---------- */
  const passed = h("b", {}), need = h("b", {}), needWord = h("span", { class: "mid" }, "need you"), spent = h("b", {}), limits = h("div", { class: "limits mid" });
  const needBox = h("button", { type: "button", onclick: () => ctx.open("inbox") }, need, needWord);
  const figures = h("div", { class: "figures" }, h("div", {}, passed, h("span", { class: "mid" }, "passed today")), needBox,
    h("div", { title: "What today's sessions would cost at API prices. On a subscription you do not pay this." }, spent, h("span", { class: "mid" }, "spent today, API prices")));

  function drawFigures() {
    const start = midnight(new Date(d.now * 1000)) / 1000;
    const done = ticketGroups(d, "").find(g => g.id === "passed");
    set(passed, String(done ? done.rows.filter(r => r.t.mtime >= start).length : 0));
    const s = standing(all, ctx.lists, ctx.customer());
    set(need, s.text); need.className = s.n ? "red" : "";
    needBox.title = s.words; needBox.setAttribute("aria-label", `Inbox: ${s.words}`);
    set(spent, d.cost && d.cost.today != null ? money(d.cost.today) : "–");
    // the header has no room for the limits on a phone: they are here
    const u = d.usage || {}, windows = u.windows || [];
    once(limits, [windows, u.note], () => [...windows.map(w => h("p", {}, limitLine(w))), u.note ? h("p", {}, u.note) : null].filter(Boolean));
  }

  /* ---------- your sessions ---------- */
  const sessions = new Map();                  // address -> its line and panel, kept so that what you typed stays
  const sessionCount = h("small", { class: "mid" }), sessionList = h("div", {}), noSessions = h("p", { class: "mid" });

  function session(address) {
    const dot = h("u", { "aria-hidden": "true" }), name = h("strong", {}), says = h("span", {}), long = h("span", { class: "red" }), meta = h("small", {});
    const line = h("button", { type: "button", class: "session", "aria-expanded": "false" }, dot, name, h("span", { class: "says" }, says, long), meta);
    const info = h("p", { class: "mid" }), area = h("textarea", {}), label = h("label", {}, h("span", {}), area);
    const why = h("p", { class: "mid" }), answer = button("Answer in Inbox", "main", () => ctx.open("inbox"));
    const send = button("Send", "main"), look = button("Show output"), esc = button("Interrupt (Esc)"), end = button("End session"),
      mute = button("", "soft"), tickets = button("Show its tickets"), note = h("p", { role: "status" });
    const out = h("pre", { class: "screen", hidden: "" });
    esc.title = "Presses Esc in this session, which stops what it is doing.";
    end.title = "Ends this session's program. Its terminal closes.";
    mute.title = "No pushes for this session until you unmute it or it ends.";
    const panel = h("div", { class: "panel", hidden: "" }, info, why, label, h("div", { class: "do" }, send, answer, look, esc, end, mute, tickets), note, out);
    const s = { el: h("div", {}, line, panel), line, panel, dot, name, says, long, meta, info, area, label, why, answer, send, look, esc, end, mute, tickets, note, out,
                open: false, sending: false, row: null };
    line.onclick = () => { s.open = !s.open; drawSessions(); };
    area.oninput = () => drawSession(s);
    // the answer to a click shows at the session; a failure also in the line under the header when the session is out of sight
    const tell = (r, good, what) => {
      const error = r.error || "Failed";
      note.className = r.ok ? "good" : "err"; note.textContent = r.ok ? good : error;
      if (!r.ok && !visible(note)) ctx.failed(s.row.customer, `${what}: ${error}`);
    };
    const named = () => `${s.row.label} (${address})`;
    send.onclick = async () => {
      const text = area.value, what = `The message to ${named()} was not sent`;
      s.sending = true; note.textContent = ""; drawSession(s);
      const r = await ctx.post("/api/message", { address, text });
      s.sending = false;
      if (r.ok && area.value === text) area.value = "";
      tell(r, "Sent.", what); drawSession(s);
    };
    look.onclick = async () => {
      let text = null;
      try { const r = await ctx.get("/api/screen?address=" + encodeURIComponent(address)); text = r.ok ? (await r.json()).text : null; } catch (e) {}
      out.hidden = false; out.textContent = text == null ? "Could not read this terminal." : (text || "(screen is empty)"); out.scrollTop = out.scrollHeight;
    };
    esc.onclick = async () => { const what = `Esc did not reach ${named()}`; tell(await ctx.post("/api/control", { address, action: "interrupt" }), "Done.", what); };
    end.onclick = async () => {
      const what = `${named()} was not ended`;
      if (!confirm(`End the session ${named()}? What it has not saved or committed is lost.`)) return;
      const r = await ctx.post("/api/control", { address, action: "end" });
      tell(r, "Done.", what);
      if (r.ok) { ctx.toast(`Ended ${s.row.label}`); ctx.tick(); }
    };
    mute.onclick = async () => {
      const on = mute.dataset.on === "1", what = `Mute was not saved for ${named()}`;
      const r = await ctx.post("/api/mute", { address, on });
      if (r.ok) { note.textContent = ""; ctx.tick(); } else tell(r, "", what);
    };
    tickets.onclick = () => {
      filter = filter === s.row.cwd ? "" : s.row.cwd; filterName = s.row.label;
      drawTickets();
      if (filter) ticketSection.scrollIntoView({ block: "start" });
    };
    return s;
  }

  function drawSession(s) {
    const row = s.row, gone = row.gone;
    const target = !gone && d.targets.find(t => t.address === row.address);
    const blocked = !!target && target.status === "blocked";
    s.dot.className = gone ? "" : row.state === "need" ? "bad" : row.state === "working" ? "go" : "";
    set(s.name, row.label);
    set(s.says, gone ? "no longer listed" : row.says);
    s.says.className = row.state === "need" && !gone ? "red" : "";
    set(s.long, !gone && row.minutes ? `${row.says === "working" ? "" : " · "}working ${row.minutes} min on one turn` : "");
    s.says.hidden = !gone && !!row.minutes && row.says === "working";
    set(s.meta, [row.parent ? "started by " + row.parent : "", row.agent, row.address].filter(Boolean).join(" · "));
    s.line.setAttribute("aria-expanded", String(s.open));
    s.panel.hidden = !s.open;
    set(s.info, [`terminal ${row.address}`, row.repos.length ? "in " + row.repos.map(where).join(", ") : ""].filter(Boolean).join(" · "));
    const why = gone ? "This session is gone." + (s.area.value ? " What you typed is still here." : "")
      : blocked ? "It is stopped on a prompt: answer that first. A message typed into a prompt could choose something by accident."
        : !target ? (all.mode.herdr ? "This session cannot be reached from here." : "Without Herdr this page lists the session; it cannot type into it or end it.") : "";
    set(s.why, why); s.why.hidden = !why;
    const write = !!target && !blocked;
    set(s.label.firstChild, `Message to ${row.label} (${row.address}). It is typed into this session and sent with Enter.`);
    s.area.setAttribute("aria-label", `Message to ${row.label}`);
    s.label.hidden = !(write || (gone && s.area.value));
    s.send.hidden = !write; s.send.disabled = s.sending;
    s.answer.hidden = !blocked;
    s.look.hidden = s.esc.hidden = s.end.hidden = s.mute.hidden = !target;
    if (target) { set(s.mute, target.muted ? "Unmute pushes" : "Mute pushes"); s.mute.dataset.on = target.muted ? "" : "1"; }
    s.tickets.hidden = gone || !row.repos.length;
    set(s.tickets, filter === row.cwd ? "Show all tickets" : "Show its tickets");
  }

  function drawSessions() {
    const rows = sessionRows(d), shown = new Set(rows.map(r => r.address));
    // one that ended while you were on it stays, with what you typed
    const everywhere = new Set((all.terminals || []).map(t => t.address));
    for (const [address, s] of sessions) {
      if (everywhere.has(address)) continue;
      if (!s.open && !s.area.value) sessions.delete(address);
      else if (!ctx.customer() || s.row.customer === ctx.customer()) { rows.push({ ...s.row, gone: true }); shown.add(address); }
    }
    const nodes = rows.map(row => { const s = kept(sessions, row.address, () => session(row.address)); s.row = row; return s; });
    keepFocus(() => place(sessionList, nodes.map(s => s.el)));
    nodes.forEach(drawSession);
    set(sessionCount, String(rows.filter(r => !r.gone).length));
    noSessions.hidden = !!rows.length;
    set(noSessions, d.terminals && d.terminals.length ? "No agent sessions." : "No sessions known. With Herdr this lists its agent terminals.");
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
    const says = report ? `${report.agent}${report.round > 1 ? " r" + report.round : ""}: ${report.status || "writing"}${failed && report.why ? ": " + report.why : ""}` : "no report yet";
    const since = failed ? ago(report.mtime, d.now) : "";
    const note = r.earlier.length ? r.earlier.map(x => `${x.agent} ${x.status === "fail" ? "failed" : "is blocked"}`).join(" and ") + " earlier" : "";
    const rest = [note, since, where(r.ws)].filter(Boolean).join(" · ");
    once(e.who, [says, rest, r.rounds, failed], () => [
      r.rounds ? h("strong", { class: "red" }, `round ${r.rounds} · `) : null,
      h("span", { class: failed ? "says red" : "says" }, says), h("span", { class: "rest" }, ` · ${rest}`)].filter(Boolean));
    e.who.classList.toggle("loud", !!(failed || note || r.rounds));
    e.title = [titleOf(r.t), says, rest].filter(Boolean).join(" · ");
    set(e.when, [r.t.cost >= 0.5 ? "~$" + Math.round(r.t.cost) : "", age(r.t.mtime, d.now)].filter(Boolean).join(" · "));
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
      for (const r of g.rows.slice(0, SHOWN)) { used.add(r.key); nodes.push(ticketEl({ ...r, group: g.id })); }
      if (g.rows.length > SHOWN) nodes.push(kept(heads, g.id + ":more", () => ({ box: h("p", { class: "mid more" }) })).box);
      if (g.rows.length > SHOWN) set(nodes[nodes.length - 1], `${g.rows.length - SHOWN} more: History lists every report per ticket.`);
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
    const text = task.value, ws = d.workspaces.find(w => w.path === repo.value) || {};
    const c = click(ws.customer, `The new session in ${ws.repo} was not started`), mine = c.from;
    mine.starting = true; startButtons();
    const r = await ctx.post("/api/start", { ws: repo.value, task: text });
    mine.starting = false; startButtons(); c.answer(r, "Started. It appears in the office in a moment.");
    if (r.ok) { if (mine.task === text) mine.task = ""; if (mine === form && task.value === text) task.value = ""; }
  };
  repo.onchange = () => { said.textContent = ""; form.noRepo = false; startButtons(); };
  keep.onclick = async () => {
    const name = task.value.trim() && prompt("A short name for this template:");
    if (!name) return;
    const c = click("", `The template "${name}" was not saved`);
    const r = await ctx.post("/api/templates", { templates: [...(all.templates || []).filter(t => t.name !== name), { name, task: task.value }] });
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
        if (!confirm(`Remove the template "${t.name}"?`)) return;
        const r = await ctx.post("/api/templates", { templates: (all.templates || []).filter(x => x.name !== t.name) });
        if (!r.ok) ctx.failed("", `The template "${t.name}" was not removed: ${r.error || "Failed"}`);
        ctx.tick();
      } }, "×");
      return h("span", {}, use, drop);
    }));
    set(how, `Runs "${d.startWith}" in a new Herdr terminal in the repo you pick, with your task as its first prompt.`);
    const repos = d.workspaces.map(ws => [ws.path, where(ws)]), sig = JSON.stringify(repos);
    if (switched || repo.dataset.sig !== sig) {
      // a repo that is gone while you typed for it leaves the choice empty: the first would get what was meant for another
      const want = switched ? form.ws : repo.value;
      repo.replaceChildren(...repos.map(([value, text]) => h("option", { value }, text))); repo.dataset.sig = sig;
      const there = !!want && repos.some(r => r[0] === want);
      form.noRepo = !there && !!task.value && !!d.customers.length && !!(want || form.noRepo);
      if (there) repo.value = want; else if (form.noRepo) repo.selectedIndex = -1;
    }
    startButtons();
  }

  const ticketSection = h("section", {}, heading("Tickets, last 7 days", select), noTickets, ticketList, boards);
  const el = h("section", { class: "work", id: "view-work" }, h("div", { class: "wrap" }, h("h1", { class: "sr" }, "Work"), figures, limits,
    h("section", {}, heading("Sessions", sessionCount), noSessions, sessionList), ticketSection, startSection, history.el, reader.el));

  return {
    el,
    update(next) {
      all = next;
      const customer = all.customers.find(c => c.id === ctx.customer());
      d = customer ? forCustomer(all, customer) : all;
      drawFigures(); drawSessions(); drawTickets(); drawBoards(); drawStart(); history.update(d);
    },
    show() {},
  };
}

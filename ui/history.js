// History, folded away under Work, and the reader of one ticket. Report and ticket texts come from files that
// others write: they go in as text only.

import { h, ago, clock, dayClock, once } from "./dom.js";
import { markdown } from "./markdown.js";
import { createHours } from "./hours.js";

const HOUR = 3600;
export const money = v => "$" + (v >= 100 ? Math.round(v) : v.toFixed(2));
const tokens = n => (n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n));
export const where = ws => [ws.customer, ws.repo].filter(Boolean).join(" · ");
export const titleOf = t => (t.title || "").replace(/^Brief · /, "");
// a reason without the commit it was checked at: that is in the report itself
export const reason = why => (why || "").replace(/\s*·\s*[0-9a-f]{7,40}$/, "");
const span = sec => { const m = Math.round(sec / 60); return m < 1 ? "under a minute" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
const resets = ts => {
  const t = new Date(ts * 1000);
  return "resets " + (new Date().toDateString() === t.toDateString() ? "" : t.toLocaleDateString([], { weekday: "short" }) + " ") + clock(ts);
};
export const limitLine = w => `${w.label}: ${Math.max(0, Math.min(100, Math.round(100 - w.usedPct)))}% left${w.resetsAt ? ", " + resets(w.resetsAt) : ""}`;

/* Events newest first. "New brief" events of one ticket within an hour of the newest of them become that one, with a count. */
export function foldEvents(events) {
  const out = [], open = new Map();            // ticket -> its line that still takes briefs
  for (const e of events) {
    if (e.kind !== "brief") { out.push(e); continue; }
    const key = JSON.stringify([e.repo, e.ticket]), line = open.get(key);
    if (line && line.ts - e.ts <= HOUR) line.count = (line.count || 1) + 1;
    else { const copy = { ...e }; open.set(key, copy); out.push(copy); }
  }
  return out;
}

/* ---------- a ticket's brief and reports, to read ---------- */
export function createReader(ctx, sender) {
  const dlg = h("dialog", { class: "reader" });
  const typed = new Map();                     // ticket -> the message you half typed, and to which session
  let refresh = null, talk = null;             // of the open message form, and the ticket's Discuss
  dlg.onclick = e => { if (e.target === dlg) dlg.close(); };
  // Back leaves the view under it: an open dialog would keep the page it cannot be seen on from being used
  for (const left of ["popstate", "hashchange"]) addEventListener(left, () => dlg.close());

  function form(ws, t, key) {
    // the sessions in this repo come first
    const here = x => x.cwd === ws.path || (x.cwd || "").startsWith(ws.path + "/");
    const sessions = () => {
      const all = ctx.state(), terminals = new Map((all.terminals || []).map(x => [x.address, x]));
      return (all.targets || []).filter(x => x.status !== "blocked" && (!ctx.customer() || x.customer === ctx.customer()))
        .sort((a, b) => (here(b) - here(a)) || (a.child - b.child))
        .map(x => ({ address: x.address, who: ctx.sessions.of(terminals.get(x.address)), text: `${x.label} (${x.address})${here(x) ? ", in this repo" : ""}` }));
    };
    if (!sessions().length) return [];
    const newest = t.reports.reduce((a, b) => (!a || b.mtime > a.mtime ? b : a), null);
    const failed = newest && (newest.status === "fail" || newest.status === "blocked") ? newest : null;
    const why = failed ? reason(failed.why) : "";
    const usual = failed ? `Please pick up ${t.id} again: ${failed.agent} reported ${failed.status}${why ? " (" + why + ")" : ""}.`
      : `Please give me a short status on ${t.id}.`;
    const kept = typed.get(key);
    const to = h("select", { "aria-label": "Session" }), words = h("textarea", { "aria-label": "Message about this ticket" });
    const sent = h("p", { class: "mid", role: "status" }), tell = h("button", { type: "button", class: "b main" }, "Send to this session");
    let chosen = kept ? kept.to : sessions()[0].who, sending = false, lost = false;
    words.value = kept ? kept.text : usual;
    // the list follows the sessions: the name beside the box is the one the message goes to
    refresh = () => {
      const now = sessions();
      once(to, now.map(x => [x.who, x.text]), () => now.map(x => h("option", { value: x.who }, x.text)));
      const there = now.some(x => x.who === chosen);
      if (there) to.value = chosen; else to.selectedIndex = -1;
      if (!there) { sent.className = "err"; sent.textContent = "The session you chose has ended or is stopped on a prompt. Pick another one."; }
      else if (lost) sent.textContent = "";
      lost = !there;
      tell.disabled = !there || sending;
    };
    words.oninput = () => typed.set(key, { text: words.value, to: chosen });
    to.onchange = () => { chosen = to.value; if (typed.has(key)) typed.get(key).to = chosen; sent.textContent = ""; lost = false; refresh(); };
    tell.onclick = async () => {
      const target = sessions().find(x => x.who === chosen), text = words.value;
      if (!target || sender.quiet()) return;
      sending = true; tell.disabled = true;
      const r = await sender.send("/api/message", { address: target.address, text }, chosen);
      sending = false; tell.disabled = false;
      if (!r) return;
      sent.className = r.ok ? "good" : "err"; sent.textContent = r.ok ? "Sent." : (r.error || "Failed");
      if (r.ok && typed.get(key)?.text === text) typed.delete(key);
      else if (!r.ok && !(dlg.open && sent.isConnected)) ctx.failed(ws.customer, `The message about ${t.id} was not sent: ${sent.textContent}`);
    };
    refresh();
    return [h("h3", {}, "Tell a session about this ticket"), h("div", { class: "form" }, to, words, h("div", { class: "do" }, tell, sent))];
  }

  return {
    el: dlg,
    update() { if (dlg.open && refresh) refresh(); if (dlg.open && talk) talk.update(); },
    typed: () => [...typed.values()].some(t => t.text.trim()),
    async open(ws, t) {
      ctx.hold();                                // it opens over the line you clicked
      refresh = null;
      const key = ws.path + "|" + t.id;
      const body = h("div", { class: "body" }, "Loading…");
      // the reports formatted, or as they were written: the choice is kept in this browser
      let plain = ctx.prefs.get("plain", "") === "1";
      const reports = [];                       // [node, file] of each text shown
      const show = ([node, f]) => {
        const cut = f.cut ? "… (cut here; the file is longer)" : "";
        node.replaceChildren(...(plain ? [h("pre", {}, f.text + (cut && "\n" + cut))]
          : [h("div", { class: "md" }, markdown(f.text)), ...(cut ? [h("p", { class: "mid" }, cut)] : [])]));
      };
      const raw = h("button", { type: "button", class: "b", "aria-pressed": String(plain) }, "Plain text");
      raw.onclick = () => {
        plain = !plain;
        ctx.prefs.set("plain", plain ? "1" : "0");
        raw.setAttribute("aria-pressed", String(plain));
        reports.forEach(show);
      };
      talk = ctx.discuss.part({ about: { ticket: { ws: ws.path, id: t.id } }, customer: ws.customer, title: t.id, repos: () => [[ws.path, ws.repo]],
        locked: sender.quiet, moved: sender.moved, shown: () => dlg.open, leave: () => dlg.close() });
      dlg.replaceChildren(h("div", { class: "bar" }, h("b", {}, `${t.id} · ${titleOf(t)}`, h("span", { class: "mid" }, where(ws))), talk.button, raw,
        h("button", { type: "button", class: "b", onclick: () => dlg.close() }, "Close")), talk.box, body);
      dlg.setAttribute("aria-label", `${t.id} · ${titleOf(t)}`);
      dlg.dataset.key = key;
      if (!dlg.open) dlg.showModal();
      let data = null;
      try {
        const r = await ctx.get(`/api/ticket?ws=${encodeURIComponent(ws.path)}&id=${encodeURIComponent(t.id)}`);
        data = r.ok ? await r.json() : null;
      } catch (e) {}
      if (dlg.dataset.key !== key || !body.isConnected) return;      // another ticket was opened meanwhile
      if (!data) return body.replaceChildren("Could not read this ticket.");
      sender.moved();                            // the message box and its button arrive only now
      // first the report that decides the ticket's group, then what you can say about it, then the rest
      const newest = list => [...list].sort((a, b) => b.mtime - a.mtime);
      const decides = newest(t.reports.filter(r => r.file !== "brief.md"))[0];
      const lead = decides && data.files.find(f => f.file === decides.file), brief = data.files.find(f => f.file === "brief.md");
      const others = newest(data.files.filter(f => f !== lead && f !== brief));
      const when = f => h("span", { class: "mid" }, dayClock(f.mtime));
      const text = f => {
        const one = [h("div", { class: "report" }), f];
        reports.push(one); show(one);
        return one[0];
      };
      const whole = f => [h("h3", {}, f.file, when(f)), text(f)];
      body.replaceChildren(...(lead ? whole(lead) : []), ...form(ws, t, key), ...others.flatMap(whole),
        // the brief is last and folded, unless it is all there is
        ...(!brief ? [] : lead || others.length ? [h("details", {}, h("summary", {}, brief.file, when(brief)), text(brief))] : whole(brief)),
        ...(data.files.length ? [] : ["This ticket has no files yet."]));
    },
  };
}

/* ---------- history ---------- */
const block = (title, hint, ...kids) => h("section", {}, h("h3", {}, title), hint ? h("p", { class: "mid" }, hint) : null, ...kids);
const kv = (key, value) => h("div", { class: "kv" }, h("b", {}, key), h("span", {}, value));
const entry = (tone, text, src) => h("div", { class: "entry" }, h("u", { class: tone, "aria-hidden": "true" }),
  h("p", {}, text, src ? h("span", { class: "mid" }, ` · ${src}`) : null));
const none = text => h("p", { class: "mid" }, text);

function timelineLine(e) {
  const at = clock(e.ts);
  if (e.kind === "asked") return entry("", `${at}  ${e.who} ${e.what === "blocked" ? "stopped on a prompt" : "finished and waits for your reply"}`);
  if (e.kind === "answered") return entry("go", `${at}  ${e.who} ${e.how === "closed without an answer" ? "was closed without an answer" : "got its answer " + e.how}`, `it waited ${span(e.waited)}`);
  if (e.kind === "brief") return entry("", `${at}  ${e.ticket}: new brief${e.count ? ` (${e.count} times)` : ""}`, e.repo);
  const tone = e.status === "pass" ? "go" : e.status === "fail" || e.status === "blocked" ? "bad" : "";
  return entry(tone, `${at}  ${e.ticket}: ${e.who} reported${e.status ? " " + e.status : ""}${e.round > 1 ? `, round ${e.round}` : ""}`, e.repo);
}

function today(d) {
  const events = d.today ? d.today.events : [], out = [];
  const asked = events.filter(e => e.kind === "asked" || e.kind === "answered");
  if (!d.only) out.push(block("Waiting on you, today", "Each question and how long it waited for an answer. Only counted while the office runs.",
    ...(asked.length ? asked.map(timelineLine) : [none("Nothing.")])));
  const lines = foldEvents(events.filter(e => e.kind === "report" || e.kind === "brief"));
  out.push(block("Timeline", `Newest first: today's briefs and reports as the agents write them.${d.only
    ? " Waiting times, the last night and the last 7 days are counted for all customers together: choose All to see them." : ""}`, ...(lines.length ? lines.map(timelineLine) : [none("Nothing.")])));
  return out;
}

function nightAndWeek(d) {
  if (d.only) return [];
  const n = d.night, week = d.week || [], top = Math.max(1, ...week.map(r => r.spend));
  const list = a => (a.length ? a.join(", ") : "none");
  const main = d.cost?.mainOnly;
  return [n ? block(n.over ? "Last night" : "Tonight so far", `From ${clock(n.from)} to ${clock(n.to)}. A ticket counts by its last report in that time.`,
    kv("Ended on a pass", list(n.passed)), kv("Ended on a fail or block", list(n.failed)), kv("Questions for you", String(n.asked)),
    kv("Spend", `${money(n.spend)} at API prices${main ? ", main sessions only" : ""}`)) : null,
  block("Last 7 days", `Reports and waiting times are counted from the day the office first ran.${main ? " Spend: main sessions only." : ""}`,
    h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ...["Day", "Spend", "", "Reports", "Failed", "Waited on you"].map(x => h("th", {}, x)))),
      h("tbody", {}, ...week.map(r => h("tr", {},
        h("td", {}, new Date(r.day * 1000).toLocaleDateString([], { weekday: "short", day: "numeric" })),
        h("td", {}, "$" + r.spend.toFixed(0)), h("td", { class: "spendbar" }, h("i", { style: `width:${Math.round(100 * r.spend / top)}%` })),
        h("td", {}, String(r.reports)), h("td", {}, String(r.failed)), h("td", {}, r.waits ? `${r.waits} times, ${span(r.waited)}` : "–")))))))];
}

// the rows of the largest projects are those of everyone, so they can add up to less than this
const onlyTotal = (d, text) => (d.only ? kv(`${d.only.name}, all projects`, text) : null);

// what each customer cost, above the projects
function perCustomer(d, c) {
  const names = new Map((d.customers || []).map(x => [x.id, x.name]));
  return (c.byCustomer || []).map(r => kv(names.get(r.customer) || r.customer, `${money(r.today)} today · ${money(r.week)} in 7 days`));
}

function spend(d) {
  const c = d.cost || {}, x = d.codex;
  const costly = d.workspaces.flatMap(ws => ws.tickets).filter(t => t.cost >= 0.5).sort((a, b) => b.cost - a.cost).slice(0, 6);
  const projects = c.byProject || [];
  const out = [block("Spend", c.mainOnly ? `${c.note} Main sessions only.` : c.note,
    ...(c.today == null ? [] : d.only ? [onlyTotal(d, `${money(c.today || 0)} today · ${money(c.week || 0)} in 7 days`)] : perCustomer(d, c)),
    projects.length ? h("h3", {}, "By project") : null,
    ...projects.map(r => kv(r.project, `${money(r.today)} today · ${money(r.week)} in 7 days`)),
    costly.length ? kv("Most expensive tickets, 7 days", costly.map(t => `${t.id} ~${money(t.cost)}`).join(" · ")) : null,
    costly.length ? none(`A session in a folder named after a ticket counts for that ticket; otherwise its spend goes to the tickets that were active in its folder at that moment, which is an estimate.${d.only ? "" : ` ${money(c.unassigned || 0)} belongs to no ticket: coordination between tickets, and tickets older than 7 days.`}`) : null,
    projects.length ? null : none(d.only && c.today != null ? "None of the largest projects is this customer's." : "No cost data yet."))];
  if (x) out.push(block("Codex", "From Codex's own session logs: tokens, not money. A session counts for the day it last wrote.",
    x.windows.length ? kv("Plan limits", x.windows.map(limitLine).join(" · ")) : null,
    onlyTotal(d, `${tokens(x.today)} today · ${tokens(x.week)} in 7 days`),
    ...x.byProject.map(r => kv(r.project, `${tokens(r.today)} today · ${tokens(r.week)} in 7 days · ${r.sessions} session${r.sessions === 1 ? "" : "s"}`))));
  return out;
}

function questionLog(d) {
  const rows = d.questions.history.map(q => entry(q.status === "answered" ? "go" : "", `${q.name}: ${q.answer || ""}`,
    `terminal ${q.address} · asked ${ago(q.askedAt, d.now)}${q.answeredAt ? " · closed " + ago(q.answeredAt, d.now) : ""}`));
  return [block("Question log", "The last 40 questions and how each was answered. Green means answered from this page.", ...(rows.length ? rows : [none("Nothing.")]))];
}

export function createHistory(ctx) {
  const record = createHours(ctx);
  const parts = { spend: h("div", {}), today: h("div", {}), night: h("div", {}), log: h("div", {}) };
  const el = h("details", { class: "history" }, h("summary", {}, h("h2", {}, "History")), parts.spend, record.el, parts.today, parts.night, parts.log);
  let d = null;

  // built only while it is open, and anew only when something changed, so a selection in it stays
  function draw() {
    if (!d || !el.open) return;
    record.update(d);
    const minute = Math.floor(d.now / 60), only = d.only && d.only.id;
    once(parts.today, [only, d.today && d.today.events], () => today(d));
    once(parts.night, [only, d.night && [d.night.over, d.night.from, Math.floor(d.night.to / 60), d.night.passed, d.night.failed, d.night.asked, d.night.spend], d.week], () => nightAndWeek(d).filter(Boolean));
    once(parts.spend, [only, d.cost, d.codex, d.workspaces.map(w => w.tickets.map(t => Math.round(t.cost * 100)))], () => spend(d));
    once(parts.log, [minute, d.questions.history], () => questionLog(d));
  }
  el.addEventListener("toggle", draw);
  return { el, update(next) { d = next; draw(); } };
}

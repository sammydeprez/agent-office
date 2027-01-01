// Office: the 3D room, and one panel beside it that says who is stopped and who works on what. panel() only
// works things out; createOfficeView() draws. Names and titles come from other people: they go in as text only.
// The room itself (office3d.js) is loaded and started the first time this view is opened; it draws nothing
// while it is out of sight.

import { h, age, ago, once, prefs } from "./dom.js";
import { forCustomer } from "../followups.js";
import { where } from "./history.js";
import { aboutOf, lineOf } from "./discuss.js";

const STATE_TEXT = { working: "Working", blocked: "Needs you", recent: "Just wrote a report", present: "Terminal open", away: "On a break" };
const tickets = a => [...new Set(a.now.map(e => e.ticket))].join(", ");

/* Stopped: every question that waits for an answer, under the name the Inbox gives it, and whoever else the
   room shows as stopped. */
export function panel(d, lists) {
  const asked = d.questions.open.filter(q => q.ask).sort((a, b) => a.askedAt - b.askedAt);
  const stopped = asked.map(q => {
    const about = aboutOf(d, lists, q.address);
    return { name: about ? about.who : q.name, text: about ? lineOf(about, q) : q.title, id: q.id, ts: q.askedAt };
  });
  const waits = new Set(asked.map(q => q.address));
  for (const a of d.agents) if (a.state === "blocked" && !a.now.some(e => waits.has(e.address))) stopped.push({ name: a.name, agent: a.name, text: tickets(a) });
  return { stopped, working: d.agents.filter(a => a.state === "working").map(a => ({ name: a.name, text: tickets(a) })) };
}

/* Name tags in the room: no name may lie under another. A tag is its name with, above it, sometimes a bubble
   ("On SHOP-1"). x, y is the point above its person's head where the tag belongs; a place is how far it is from
   there (dx, dy) and how much of it is shown (level). */
const FULL = 0, SHORT = 1, BARE = 2, GONE = 3;       // BARE: short name and no bubble
const SETTLE = 1500;                                  // ms a better place has to stay free before a tag takes it
const within = (v, low, high) => Math.max(low, Math.min(high, v));

export function tagBoxes(t, level, dx, dy, area) {
  if (level === GONE) return [];
  const [nw, nh] = [level ? t.short : t.name[0], t.name[1]], bubble = level < BARE ? t.bubble : null;
  const w = Math.max(nw, bubble ? bubble[0] : 0), hh = nh + (bubble ? bubble[1] + 2 : 0);
  const here = t.x >= 0 && t.x <= area.w && t.y >= 0 && t.y <= area.h + hh;      // somebody zoomed out of sight keeps the tag with him
  const x = here ? within(t.x + dx, w / 2, area.w - w / 2) : t.x + dx, y = here ? within(t.y + dy, hh, area.h) : t.y + dy;
  const box = (bw, y0, y1) => ({ x0: x - bw / 2, x1: x + bw / 2, y0, y1 });
  return [box(nw, y - nh, y), ...(bubble ? [box(bubble[0], y - hh, y - nh - 2)] : [])];
}

// a little up or aside, nearest first
function nearBy(t, level) {
  const w = Math.max(level ? t.short : t.name[0], level < BARE && t.bubble ? t.bubble[0] : 0);
  const up = t.name[1] + 3, side = w * .55, beside = w + 3, tall = up + (level < BARE && t.bubble ? t.bubble[1] + 2 : 0);
  return [[0, 0], [0, -up], [-side, 0], [side, 0], [-side, -up], [side, -up], [0, -2 * up], [0, -tall], [-beside, 0], [beside, 0],
          [-side, -2 * up], [side, -2 * up], [-beside, -up], [beside, -up]];
}
// for who must be named and has no room nearby: any free place, the nearest first and below only when nothing else is left
function farOff(t, level) {
  const w = level ? t.short : t.name[0], out = [];
  for (let i = -8; i <= 8; i++) for (let j = -12; j <= 6; j++) out.push([i * (w / 2 + 2), j * (t.name[1] + 3)]);
  const cost = ([x, y]) => Math.hypot(x, y > 0 ? y * 3 : y);
  return out.sort((a, b) => cost(a) - cost(b));
}

/* tags: { id, x, y, rank (lower is placed first and gives way to nobody after it), keep (never left out),
   urgent (keeps the bubble), name: [w, h], short: width of the name cut short, bubble: [w, h] or null }.
   state: a Map that lives between calls, so that a tag only moves when it has to.
   Returns places (id -> { dx, dy, level }) and waiting: a tag has a better place in view. */
export function arrangeTags(tags, area, state, now) {
  const placed = [], places = new Map();
  let waiting = false;
  for (const t of [...tags].sort((a, b) => a.rank - b.rank || (a.id < b.id ? -1 : 1))) {
    const levels = [FULL, t.short < t.name[0] ? SHORT : null, t.bubble && !t.urgent ? BARE : null].filter(l => l !== null);
    const boxes = p => tagBoxes(t, p.level, p.dx, p.dy, area);
    const free = (p, gap) => boxes(p).every(a => placed.every(b => a.x1 + gap <= b.x0 || b.x1 + gap <= a.x0 || a.y1 + gap <= b.y0 || b.y1 + gap <= a.y0));
    const find = (among, gap, spots = nearBy) => {
      for (const level of among) for (const [dx, dy] of spots(t, level)) if (free({ level, dx, dy }, gap)) return { level, dx, dy };
      return null;
    };
    const was = state.get(t.id);
    let at = null;
    if (was && (was.level === GONE ? !t.keep : levels.includes(was.level) && free(was, 2))) {          // gives way just before they touch
      const nearer = (t, level) => nearBy(t, level).filter(([x, y]) => Math.hypot(x, y) < Math.hypot(was.dx, was.dy) - 8)
        .sort((a, b) => Math.hypot(...a) - Math.hypot(...b));
      const better = find(levels.filter(l => l < was.level), 5) || find(levels.filter(l => l === was.level), 5, nearer);
      const since = better ? was.since ?? now : null;
      if (better && now - since >= SETTLE) at = better;
      else { at = { ...was, since }; waiting = waiting || !!better; }
    }
    if (!at) {
      const last = levels[levels.length - 1];
      at = find(levels, 3) || (!t.keep ? { level: GONE, dx: 0, dy: 0 } : find([last], 2, farOff) || { level: last, dx: 0, dy: 0 });
    }
    state.set(t.id, at);
    const shown = boxes(at);
    placed.push(...shown);
    places.set(t.id, { level: at.level, dx: shown.length ? (shown[0].x0 + shown[0].x1) / 2 - t.x : 0, dy: shown.length ? shown[0].y1 - t.y : 0 });
  }
  for (const id of [...state.keys()]) if (!places.has(id)) state.delete(id);
  return { places, waiting };
}

export function createOfficeView(ctx) {
  let d = null, lib = null, room = null, building = false, broken = false, tries = 0, colours = "", selected = null;
  const stage = h("div", { class: "stage" }), detail = h("div", { class: "who", hidden: "" });
  const stoppedHead = h("h2", {}), stopped = h("div", {}), workingHead = h("h2", {}), working = h("div", {});
  const side = h("aside", { "aria-label": "Who works on what" }, detail, stoppedHead, stopped, workingHead, working);
  const el = h("section", { class: "office", id: "view-office" }, h("h1", { class: "sr" }, "Office"), stage, side);

  const wanted = () => (d.themes || []).find(t => t.id === prefs.get("theme", ""));      // room colours of your own

  function select(name) {
    ctx.hold();                                  // the details come or go above the lines: what was under the pointer moves
    selected = selected === name ? null : name;
    if (room) room.setSelected(selected);
    draw();
    if (selected) side.scrollTop = 0;
  }
  const say = text => stage.replaceChildren(h("p", { class: "nogl" }, text));
  async function start() {
    if (building || room || broken) return;
    building = true;
    try {
      // a browser keeps a failed import as failed: another try asks under another address
      if (!lib) lib = await ctx.loadRoom("/office3d.js" + (tries ? "?again=" + tries : ""));
    } catch (e) {
      tries++; building = false;
      return say("The room could not be loaded. It is tried again at the next update. The list still works.");
    }
    try {
      stage.replaceChildren();
      const own = wanted();
      colours = JSON.stringify(own ? own.room : null);
      room = lib.createOffice(stage, { colors: own && own.room, arrange: arrangeTags,
        onSelect: name => { if (name && name.startsWith("pm:")) ctx.open("inbox"); else if (name || selected) select(name || selected); } });
      room.setSelected(selected);
      if (!el.offsetParent) room.setVisible(false);      // another view was opened while it loaded
    } catch (e) {
      broken = true;
      say("This browser could not start 3D graphics (WebGL), so the room cannot be drawn. The list still works.");
    }
    building = false;
    if (room) draw();
  }

  // what runs now comes first; a report that was just written is listed apart, so it does not look like work
  function details(a) {
    const said = e => [e.ticket, e.via === "terminal" ? `terminal ${e.address}, ${e.status}`
      : e.via === "subagent" ? `running as a subagent, ${ago(e.mtime, d.now)}` : `${where(e)}, ${ago(e.mtime, d.now)}`];
    const running = a.now.filter(e => e.via !== "report").slice(0, 6).map(said), reports = a.now.filter(e => e.via === "report").slice(0, 6).map(said);
    if (!a.now.length && a.last) running.push([`Last: ${a.last.ticket}`, `${where(a.last)}, ${ago(a.last.mtime, d.now)}`]);
    const asked = d.questions.open.find(q => q.ask && a.now.some(e => e.address === q.address));
    const work = ([what, more]) => h("p", { class: "work-line" }, h("b", {}, what), " ", h("span", { class: "mid" }, more));
    once(detail, [a.name, a.role, a.state, running, reports, asked && asked.id], () => [
      h("div", { class: "head" }, h("p", {}, h("b", {}, a.name), " ", h("span", { class: "mid" }, a.role)),
        h("button", { type: "button", class: "link", onclick: () => select(a.name) }, "Close")),
      h("p", { class: a.state === "blocked" ? "red" : "mid" }, STATE_TEXT[a.state] + (running.length > 1 ? ` (${running.length})` : "")),
      ...running.map(work),
      reports.length ? h("p", { class: "mid sub" }, "Reports") : null,
      ...reports.map(work),
      running.length || reports.length ? null : h("p", { class: "mid" }, "Nothing in the last 7 days"),
      asked ? h("button", { type: "button", class: "b main", onclick: () => ctx.open("inbox", asked.id) }, "Answer in Inbox") : null].filter(Boolean));
  }

  const line = (r, kind, onclick) => h("button", { type: "button", class: "line " + kind, title: r.text || "", onclick },
    h("u", { "aria-hidden": "true" }), h("strong", {}, r.name), h("span", {}, r.text || ""), h("small", {}, r.ts ? age(r.ts, d.now) : ""));

  function draw() {
    if (!d) return;
    const got = panel(d, ctx.lists), a = d.agents.find(x => x.name === selected);
    detail.hidden = !a;
    if (a) details(a);
    stoppedHead.textContent = `Stopped (${got.stopped.length})`;
    once(stopped, got.stopped.map(r => [r.name, r.text, r.id, r.ts && age(r.ts, d.now)]), () => got.stopped.length
      ? got.stopped.map(r => line(r, "stopped", () => (r.id ? ctx.open("inbox", r.id) : select(r.agent)))) : [h("p", { class: "mid" }, "Nobody is stopped.")]);
    workingHead.textContent = `Working (${got.working.length})`;
    once(working, got.working, () => got.working.length
      ? got.working.map(r => line(r, "going", () => select(r.name))) : [h("p", { class: "mid" }, "Nobody is working.")]);
    if (room) {
      room.update(d);
      room.setFrontDesk(ctx.customer() ? ctx.lists.desk(ctx.customer()) : null);
    }
  }

  return {
    el,
    update(all) {
      const customer = all.customers.find(c => c.id === ctx.customer());
      d = customer ? forCustomer(all, customer) : all;
      const own = wanted();
      if (room && colours !== JSON.stringify(own ? own.room : null)) { room.dispose(); room = null; }
      draw();
      start();
    },
    show() { if (room) room.setVisible(true); },
    hide() { if (room) room.setVisible(false); },
  };
}

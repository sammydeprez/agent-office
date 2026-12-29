// Office: the 3D room, and one panel beside it that says who is stopped and who works on what. panel() only
// works things out; createOfficeView() draws. Names and titles come from other people: they go in as text only.
// The room itself (office3d.js) is loaded and started the first time this view is opened; it draws nothing
// while it is out of sight.

import { h, age, ago, once, prefs } from "./dom.js";
import { forCustomer } from "../followups.js";
import { where } from "./history.js";

const STATE_TEXT = { working: "Working", blocked: "Needs you", recent: "Just wrote a report", present: "Terminal open", away: "On a break" };
const tickets = a => [...new Set(a.now.map(e => e.ticket))].join(", ");

/* Stopped: every question that waits for an answer, under the name the Inbox gives it, and whoever else the
   room shows as stopped. */
export function panel(d) {
  const asked = d.questions.open.filter(q => q.ask).sort((a, b) => a.askedAt - b.askedAt);
  const stopped = asked.map(q => ({ name: q.name, text: q.title, id: q.id, ts: q.askedAt }));
  const waits = new Set(asked.map(q => q.address));
  for (const a of d.agents) if (a.state === "blocked" && !a.now.some(e => waits.has(e.address))) stopped.push({ name: a.name, agent: a.name, text: tickets(a) });
  return { stopped, working: d.agents.filter(a => a.state === "working").map(a => ({ name: a.name, text: tickets(a) })) };
}

export function createOfficeView(ctx) {
  let d = null, lib = null, room = null, building = false, broken = false, colours = "", selected = null;
  const stage = h("div", { class: "stage" }), detail = h("div", { class: "who", hidden: "" });
  const stoppedHead = h("h2", {}), stopped = h("div", {}), workingHead = h("h2", {}), working = h("div", {});
  const side = h("aside", { "aria-label": "Who works on what" }, detail, stoppedHead, stopped, workingHead, working);
  const el = h("section", { class: "office", id: "view-office" }, h("h1", { class: "sr" }, "Office"), stage, side);

  const wanted = () => (d.themes || []).find(t => t.id === prefs.get("theme", ""));      // room colours of your own

  function select(name) {
    selected = selected === name ? null : name;
    if (room) room.setSelected(selected);
    draw();
    if (selected) side.scrollTop = 0;
  }
  async function start() {
    if (building || room || broken) return;
    building = true;
    try {
      lib = lib || await import("../office3d.js");
      const own = wanted();
      colours = JSON.stringify(own ? own.room : null);
      room = lib.createOffice(stage, { colors: own && own.room,
        onSelect: name => { if (name && name.startsWith("pm:")) ctx.open("inbox"); else if (name || selected) select(name || selected); } });
      room.setSelected(selected);
    } catch (e) {
      broken = true;
      stage.replaceChildren(h("p", { class: "nogl" }, "This browser could not start 3D graphics (WebGL), so the room cannot be drawn. The list still works."));
    }
    building = false;
    if (room) draw();
  }

  function details(a) {
    const lines = a.now.slice(0, 6).map(e => [e.ticket, e.via === "terminal" ? `terminal ${e.address}, ${e.status}`
      : e.via === "subagent" ? `running as a subagent, ${ago(e.mtime, d.now)}` : `${where(e)}, ${ago(e.mtime, d.now)}`]);
    if (!lines.length && a.last) lines.push([`Last: ${a.last.ticket}`, `${where(a.last)}, ${ago(a.last.mtime, d.now)}`]);
    const asked = d.questions.open.find(q => q.ask && a.now.some(e => e.address === q.address));
    once(detail, [a.name, a.role, a.state, a.now.length, lines, asked && asked.id], () => [
      h("div", { class: "head" }, h("p", {}, h("b", {}, a.name), " ", h("span", { class: "mid" }, a.role)),
        h("button", { type: "button", class: "link", onclick: () => select(a.name) }, "Close")),
      h("p", { class: a.state === "blocked" ? "red" : "mid" }, STATE_TEXT[a.state] + (a.now.length > 1 ? ` (${a.now.length})` : "")),
      ...(lines.length ? lines.map(([what, more]) => h("p", { class: "work-line" }, h("b", {}, what), " ", h("span", { class: "mid" }, more)))
        : [h("p", { class: "mid" }, "Nothing in the last 7 days")]),
      asked ? h("button", { type: "button", class: "b main", onclick: () => ctx.open("inbox", asked.id) }, "Answer in Inbox") : null].filter(Boolean));
  }

  const line = (r, kind, onclick) => h("button", { type: "button", class: "line " + kind, onclick },
    h("u", { "aria-hidden": "true" }), h("strong", {}, r.name), h("span", {}, r.text || ""), h("small", {}, r.ts ? age(r.ts, d.now) : ""));

  function draw() {
    if (!d) return;
    const got = panel(d), a = d.agents.find(x => x.name === selected);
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
    show() {},
  };
}

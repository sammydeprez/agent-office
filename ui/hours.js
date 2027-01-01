// "Hours per customer" in History: how long the agents themselves worked. The record is counted by the server, every
// hour; this only reads it. Names of roles, repos and tickets come from files: they go in as text only.

import { h, once, dayClock, date } from "./dom.js";

const FRESH = 300;        // seconds after which an open list is read again
const hours = s => (s / 3600).toFixed(1) + " h";
// a cost, with the models that have no price beside it: never a silent 0
const money = x => [x.cost || !x.unpriced.length ? "$" + x.cost.toFixed(2) : "",
  x.unpriced.length ? "no price for " + x.unpriced.join(", ") : ""].filter(Boolean).join(" + ");
const many = n => (n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n));
const thisMonth = now => { const t = new Date(now * 1000); return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}`; };
const named = month => new Date(month + "-15T12:00").toLocaleDateString([], { month: "long", year: "numeric" });
const table = (heads, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ...heads.map(x => h("th", {}, x)))),
  h("tbody", {}, ...rows.map(r => h("tr", {}, ...r.map(x => h("td", {}, x)))))));

export function createHours(ctx) {
  const shown = new Set();                   // the customers you opened stay open
  const month = h("select", { "aria-label": "Month" }), save = h("button", { type: "button", class: "b" }, "Download CSV");
  const about = h("p", { class: "mid" }, "Active: an agent itself thinks, writes or runs a tool. Waiting for you, for another agent or on a timer is left out. Clock: the time in which at least one agent was active.");
  const note = h("p", { class: "mid", role: "status" }), list = h("div", {});
  const el = h("section", { class: "hours" }, h("h3", {}, "Hours per customer"), about, h("div", { class: "do" }, month, save), note, list);
  let d = null, data = null, chosen = "", at = 0, asked = 0, failed = false;

  const address = (path, more = "") => `${path}?month=${chosen || thisMonth(d.now)}${more}`;

  async function read() {
    const mine = ++asked;
    at = d.now;
    let got = null;
    try {
      const r = await ctx.get(address("/api/hours"));
      got = r.ok ? await r.json() : null;
    } catch (e) {}
    if (mine !== asked) return;              // another month was chosen meanwhile
    failed = !got?.customers;
    if (!failed) data = got;
    draw();
  }

  function one(c, name) {
    const parts = [`${hours(c.active)} active`, `${hours(c.clock)} clock`, `${c.typed} message${c.typed === 1 ? "" : "s"} you typed`, money(c)];
    const flags = c.capped || c.leftOut ? `${c.capped} tool steps over 15 minutes are counted as 15. ${c.leftOut} longer waits for a model are left out.` : "";
    const box = h("details", { class: "hrs" }, h("summary", {}, h("b", {}, name), h("span", { class: "mid" }, parts.join(" · "))),
      h("p", { class: "mid" }, `${hours(c.model)} the model, ${hours(c.tool)} tools.${flags && " " + flags}`),
      table(["Agent", "Tool", "Active", "Cost", "Runs", "Tokens in", "Out"],
        c.agents.map(a => [a.role, a.tool, hours(a.active), money(a), String(a.runs), many(a.input + a.cacheRead + a.cacheWrite), many(a.output)])),
      table(["Ticket", "Repo", "Active", "Cost"], c.tickets.map(t => [t.ticket || "no ticket", t.repo, hours(t.active), money(t)])));
    box.open = shown.has(c.customer);
    box.addEventListener("toggle", () => { shown[box.open ? "add" : "delete"](c.customer); });
    return box;
  }

  function draw() {
    const now = thisMonth(d.now), months = [...new Set([now, ...(data?.months || [])])].sort().reverse();
    once(month, months, () => months.map(m => h("option", { value: m }, named(m))));
    month.value = chosen || now;
    note.className = failed || data?.stopped?.length ? "err" : "mid";
    note.textContent = failed ? "The record could not be read." : !data ? "Reading…"
      : [data.stopped?.length ? `Counting stopped: the customer.json of ${data.stopped.join(", ")} cannot be read. Nothing new is counted until it can.` : "",
        data.counted ? `Last counted ${dayClock(data.counted)}.` : "Not counted yet: the office counts at its start and then every hour.",
        data.from ? `Record from ${date(new Date(data.from + "T12:00"))}.` : "", data.costNote].filter(Boolean).join(" ");
    const names = new Map((d.customers || []).map(x => [x.id, x.name])), only = d.only && d.only.id;
    const rows = data && data.month === month.value ? data.customers.filter(c => !only || c.customer === only) : null;
    save.disabled = !rows?.length;
    once(list, [rows, only], () => (!rows ? [] : rows.length ? rows.map(c => one(c, names.get(c.customer) || c.customer || "No customer"))
      : [h("p", { class: "mid" }, "Nothing recorded in this month.")]));
  }

  month.onchange = () => { chosen = month.value; data = null; read(); draw(); };
  save.onclick = async () => {
    const only = d.only && d.only.id;
    try {
      const r = await ctx.get(address("/api/hours.csv", only ? "&customer=" + encodeURIComponent(only) : ""));
      if (!r.ok) throw new Error();
      const link = h("a", { download: `hours-${month.value}${only ? "-" + only : ""}.csv` });
      link.href = URL.createObjectURL(await r.blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    } catch (e) { note.className = "err"; note.textContent = "The CSV could not be made."; }
  };

  return {
    el,
    update(next) {
      d = next;
      if (!at || d.now - at >= FRESH) read();
      draw();
    },
  };
}

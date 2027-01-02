// "Hours per customer" in History: how long the agents themselves worked. The record is counted by the server, every
// hour; this only reads it. Names of roles, repos and tickets come from files: they go in as text only.

import { h, once, day, clock } from "./dom.js";

const FRESH = 300;        // seconds after which an open list is read again
const AGAIN = 4000;       // milliseconds between looks while the first count goes on
const STALE = 7200;       // the office counts every hour: older than this and a count is missing
const TICKETS = 10;
const hm = min => [min >= 60 && `${Math.floor(min / 60)} h`, (min % 60 || min < 60) && `${min % 60} min`].filter(Boolean).join(" ");
const dollars = v => "$" + (v >= 100 ? Math.round(v).toLocaleString("en-US") : v.toFixed(2));
// a cost, with the models that have no price beside it: never a silent 0
const money = x => [x.cost || !x.unpriced.length ? dollars(x.cost) : "",
  x.unpriced.length ? "no price for " + x.unpriced.join(", ") : ""].filter(Boolean).join(" + ");
const many = n => (n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n));
const counted = (n, one, more = one + "s") => `${n.toLocaleString("en-US")} ${n === 1 ? one : more}`;
// a number and its unit stay on one line
const held = text => text.replace(/(\d) (?=(?:h|min|s)\b)/g, "$1\u00a0").replace(/(\u00a0h) (?=\d)/g, "$1\u00a0");
const thisMonth = now => { const t = new Date(now * 1000); return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}`; };
const noon = day => new Date(day + "T12:00");
// the page is in English: a day is written one way, whatever the browser speaks
const named = month => noon(month + "-15").toLocaleDateString("en-GB", { month: "long", year: "numeric" });
const dayName = iso => noon(iso).toLocaleDateString("en-GB", { day: "numeric", month: "long" });
const dayOf = ts => ["today", "yesterday"].includes(day(ts)) ? day(ts) : new Date(ts * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "long" });
const stamp = ts => `${dayOf(ts)} ${clock(ts)}`;

// numbers: which columns hold figures, they stand at the right; a price may wrap, as it names the models without one
function table(label, heads, numbers, rows) {
  const price = heads.indexOf("List price");
  const cell = (tag, i, x) => h(tag, numbers.includes(i) ? { class: tag === "td" && i === price ? "num price" : "num" } : {}, x);
  return h("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": label }, h("table", {},
    h("thead", {}, h("tr", {}, ...heads.map((x, i) => cell("th", i, x)))),
    h("tbody", {}, ...rows.map(r => h("tr", {}, ...r.map((x, i) => cell("td", i, x)))))));
}

// what stands above the totals when the month is not recorded whole
function covered(data, now) {
  if (!data?.partial || !data.recorded) return "";
  const [first, last] = data.recorded, month = named(data.month), today = data.month === thisMonth(now);
  if (!today) return `${month}: only ${Number(first.slice(8))} to ${dayName(last)} is recorded.`;
  return `${month}${first.endsWith("-01") ? "" : `: recorded from ${dayName(first)}`}, up to ${stamp(data.counted)}.`;
}

// why figures are missing, if they are: only this is said in red
function problem(data, now) {
  const p = data?.problem;
  if (p?.kind === "stopped") return `Counting stopped ${stamp(p.at)}: ${p.who[0]?.startsWith("(") ? "the customers folder" : "the customer.json of " + p.who.join(", ")} cannot be read. Correct that; the next count takes up everything since.`;
  if (p && data.first) return `The first count failed ${day(p.at) === "today" ? "" : `on ${dayOf(p.at)} `}at ${clock(p.at)}. There are no figures yet. The office tries again every hour.`;
  if (p) return `The count of ${stamp(p.at)} failed. Hours after the last complete count are missing. The office tries again every hour.`;
  if (data?.counted && !data.running && now - data.counted > STALE) return `Not counted since ${stamp(data.counted)}. Hours after that are missing. The office tries again every hour.`;
  return "";
}

// the same for what stands beside the hours: these figures can be older than the hours are
function behind(stats, now) {
  if (!stats || !(stats.problem || (stats.counted && now - stats.counted > STALE))) return "";
  const what = "Delivered work, your own time and waits ", again = "The office tries again every hour.";
  if (!stats.counted) return `${what}could not be counted ${stamp(stats.problem.at)}. There are none yet. ${again}`;
  return `${what}were last counted ${stamp(stats.counted)}${stats.problem ? `; the count of ${stamp(stats.problem.at)} failed` : ""}. What is newer is missing. ${again}`;
}

export function createHours(ctx) {
  const shown = new Set(), every = new Set();        // the customers you opened stay open, and with all their tickets
  const month = h("select", { "aria-label": "Month" }), save = h("button", { type: "button", class: "b" }, "Hours per day (CSV)");
  const byTicket = h("button", { type: "button", class: "b" }, "Delivered tickets (CSV)");
  const retry = h("button", { type: "button", class: "b" }, "Try again");
  const about = h("p", { class: "mid" }), status = h("p", { role: "status" }), older = h("p", { class: "err", role: "status" }), when = h("p", { class: "mid" });
  const none = h("span", { class: "mid" }), part = h("p", { class: "part" }), list = h("div", {});
  const el = h("section", { class: "hours" }, h("h3", {}, "Hours per customer"), about, h("div", { class: "do" }, month, save, byTicket, none, retry), status, older, when, part, list);
  let d = null, data = null, chosen = "", at = 0, asked = 0, failed = false, pending = false, unsaved = "", again = 0;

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
    pending = false;
    if (!failed) data = got;
    draw();
    if (data?.first && !again) again = setTimeout(() => { again = 0; if (el.offsetParent) read(); }, AGAIN);
  }

  function figures(c) {
    // the word after each figure is read out everywhere, and seen where there are no column heads
    const cell = (k, value, word) => h("span", { class: "num " + k }, value, h("i", { class: "unit" }, " " + word));
    return [cell("active", hm(c.min), "active"), cell("cost", money(c), "list price"), cell("clock", hm(c.clockMin), "clock"),
      cell("typed", c.typed.toLocaleString("en-US"), c.typed === 1 ? "message" : "messages")];
  }

  function one(c, name) {
    const notes = [`${hm(c.modelMin)} thinking and writing, ${hm(c.toolMin)} running tools.`,
      c.capped && `${counted(c.capped, "tool step")} over 15 minutes ${c.capped === 1 ? "is" : "are"} counted as 15.`,
      c.leftOut && `${counted(c.leftOut, "longer wait")} for a model ${c.leftOut === 1 ? "is" : "are"} left out.`,
      c.unsure && `${counted(c.unsure, "tool step")} with a permission prompt nearby that could not be tied to ${c.unsure === 1 ? "it is" : "them are"} counted in full.`];
    const tickets = h("div", {});
    const drawTickets = () => {
      const all = every.has(c.customer) || c.tickets.length <= TICKETS;
      const more = h("button", { type: "button", class: "b" }, `Show all ${c.tickets.length}`);
      more.onclick = () => { every.add(c.customer); drawTickets(); };
      tickets.replaceChildren(table(`Tickets of ${name}`, ["Ticket", "Active this month", "List price", "Repo"], [1, 2],
        (all ? c.tickets : c.tickets.slice(0, TICKETS)).map(t => [t.ticket || "no ticket", hm(t.min), money(t), t.repo])), ...(all ? [] : [more]));
    };
    drawTickets();
    const box = h("details", { class: "hrs" }, h("summary", { class: "cols" }, h("b", {}, name), ...figures(c)),
      !c.customer && h("p", { class: "mid" }, "Work in folders that belong to no customer. Not in any customer's hours."),
      c.about?.length > 0 && h("div", { class: "about" }, ...c.about.map(([what, figures, more]) => h("p", {}, h("b", {}, what + ":"), " ",
        h("span", {}, held(figures), figures && more && " ", more && h("span", { class: "mid" }, held(more)))))),
      c.agents.length > 0 && h("p", { class: "mid" }, notes.filter(Boolean).join(" ")),
      c.agents.length > 0 && table(`Agents of ${name}`, ["Agent", "Active", "List price", "Runs", "Tokens in", "Tokens out", "App"], [1, 2, 3, 4, 5],
        c.agents.map(a => [a.role, hm(a.min), money(a), String(a.runs), many(a.input + a.cacheRead + a.cacheWrite), many(a.output), a.tool])),
      c.tickets.length > 0 && tickets,
      c.tickets.some(t => !t.ticket) && h("p", { class: "mid" }, "No ticket: work that could not be tied to one ticket for certain, such as coordination."));
    box.open = shown.has(c.customer);
    box.addEventListener("toggle", () => { shown[box.open ? "add" : "delete"](c.customer); });
    return box;
  }

  // agents side by side add up; the clock does not across customers, so it has no total
  function total(rows) {
    const sum = k => rows.reduce((s, c) => s + c[k], 0);
    const cost = { cost: sum("cost"), unpriced: [...new Set(rows.flatMap(c => c.unpriced))] };
    return h("p", { class: "total" }, `${hm(sum("min"))} agent hours · ${counted(sum("typed"), "message")} from you · ${money(cost)} at list price`);
  }

  function draw() {
    const now = thisMonth(d.now), months = [...new Set([now, month.value || now, ...(data?.months || [])])].sort().reverse();
    once(month, months, () => months.map(m => h("option", { value: m }, named(m))));
    month.value = chosen || now;
    about.textContent = "Active: an agent itself thinks, writes or runs a tool. Agents side by side each count. Waiting for you, for another agent or on a timer is left out. "
      + "Clock: the time in which at least one agent was active. Messages: what you typed in Claude Code, not what you typed in Codex or answered on a prompt."
      + (data?.pricesOf ? ` List price: what the counted tokens would cost at API list prices of ${data.pricesOf}, not what the subscription costs. `
        + "In four large sessions it came out 3 to 5% under Claude Code's own total." : "")
      + (d.cost?.mainOnly ? " Spend above counts main sessions only." : "");
    // a month that was not read keeps the list of months; one that is on its way keeps the figures that are there
    const mine = data?.month === month.value, here = data && !failed && (mine || pending) ? data : null;
    const wrong = failed ? `${named(month.value)} could not be read. Check that the office is running.`
      : unsaved ? `The CSV of the ${unsaved} could not be made.` : problem(here, d.now);
    status.className = wrong ? "err" : "mid";
    status.textContent = wrong || (!data ? "Reading…" : here?.first ? `First count going on. It takes about a minute; the hours appear here when it is done.` : "");
    status.hidden = !status.textContent;
    retry.hidden = !failed;
    const old = here?.older;
    const more = here && !here.first ? here.stats : null;
    // when the hours themselves are behind, that is said already
    older.textContent = more?.problem || !problem(here, d.now) ? behind(more, d.now) : "";
    older.hidden = !older.textContent;
    when.textContent = !here || here.first ? "" : [more?.counted || more?.problem ? "" : "Delivered work, your own time and waits are not counted yet.", here.counted ? `Last counted ${stamp(here.counted)}.` : "",
      here.from ? `Record from ${dayName(here.from)}.` : "",
      old ? `${counted(old.days, "day is", "days are")} counted by an earlier rule (definition ${old.definitions.join(", ")}). A day keeps it while not every log of it was counted again.` : ""].filter(Boolean).join(" ");
    when.hidden = !when.textContent;
    part.textContent = here && !here.first ? covered(here, d.now) : "";
    part.hidden = !part.textContent;
    const names = new Map((d.customers || []).map(x => [x.id, x.name])), only = d.only && d.only.id;
    const rows = here && !here.first ? here.customers.filter(c => !only || c.customer === only) : null;
    save.disabled = !rows?.length || !mine;
    const delivered = rows?.some(c => c.stats?.tickets);
    byTicket.disabled = save.disabled || !delivered;
    const merged = rows?.some(c => c.stats?.merges), tied = rows?.some(c => c.stats?.tied);
    none.textContent = !more?.counted || !rows.length || delivered ? "" : merged && !tied ? `No merge request of ${named(here.month)} could be tied to a ticket.`
      : `No delivered tickets in ${named(here.month)}.`;
    none.hidden = !none.textContent;
    list.setAttribute("aria-busy", String(Boolean(pending && rows)));
    once(list, [rows, only, here?.month], () => {
      if (!rows) return [];
      if (!rows.length) return [h("p", { class: "mid" }, `Nothing recorded${only ? ` for ${names.get(only) || only}` : ""} in ${named(here.month)}.`)];
      const heads = h("div", { class: "cols heads", "aria-hidden": "true" }, ...["Customer", "Active", "List price", "Clock", "Messages"].map((x, i) => h("span", i ? { class: "num" } : {}, x)));
      return [...(rows.length > 1 ? [total(rows)] : []), heads, ...rows.map(c => one(c, names.get(c.customer) || c.customer || "No customer"))];
    });
  }

  const choose = () => { pending = true; failed = false; unsaved = ""; read(); draw(); };
  month.onchange = () => { chosen = month.value; choose(); };
  retry.onclick = () => { month.focus(); choose(); };      // the button goes away
  const span = () => {
    const [first, last] = data.partial && data.recorded ? data.recorded : [];
    return !first ? month.value : first === last ? first : `${first}-to-${last.slice(8)}`;
  };
  const take = async (path, name, what) => {
    const only = d.only && d.only.id;
    unsaved = "";
    try {
      const r = await ctx.get(address(path, only ? "&customer=" + encodeURIComponent(only) : ""));
      if (!r.ok) throw new Error();
      const link = h("a", { download: `${name}${only ? "-" + only : ""}.csv` });
      link.href = URL.createObjectURL(await r.blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    } catch (e) { unsaved = what; }
    draw();
  };
  save.onclick = () => take("/api/hours.csv", "hours-" + span(), "hours per day");
  byTicket.onclick = () => take("/api/tickets.csv", "tickets-merged-" + month.value, "delivered tickets");       // with hours of earlier months

  return {
    el,
    update(next) {
      d = next;
      if (!at || d.now - at >= FRESH) read();
      draw();
    },
  };
}

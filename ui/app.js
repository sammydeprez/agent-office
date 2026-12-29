// The shell: the state and its live updates, the four views, the header and the line under it.

import { h, post, prefs, clock, place, once } from "./dom.js";
import { createLists } from "../followups.js";
import { createInbox, standing } from "./inbox.js";
import { shield } from "./guard.js";
import { createLives } from "./send.js";
import { createWork } from "./work.js";
import { createOfficeView } from "./office.js";
import { createSettings } from "./settings.js";

const VIEWS = { inbox: "Inbox", office: "Office", work: "Work", settings: "Settings" };
// links in old pushes and bookmarks keep working
const OLD = { needs: "inbox", followups: "inbox", board: "work", today: "work" };
export const viewOf = name => (VIEWS[name] ? name : OLD[name] || "");
const STALE = 20 * 1000;        // the server sends the state every 5 seconds

function usage(host) {
  const summary = h("summary", {}), box = h("div", { class: "pop" });
  const details = h("details", { class: "usage" }, summary, box);
  host.append(details);
  const reset = ts => {
    const t = new Date(ts * 1000);
    return "resets " + (new Date().toDateString() === t.toDateString() ? "" : t.toLocaleDateString([], { weekday: "short" }) + " ") + clock(ts);
  };
  const left = w => Math.max(0, Math.min(100, Math.round(100 - w.usedPct)));
  const of = w => (w.key === "week" ? "the week" : "the 5 hours");
  document.addEventListener("click", e => { if (details.open && !details.contains(e.target)) details.open = false; });
  return u => {
    const windows = (u && u.windows) || [], tight = [...windows].sort((a, b) => b.usedPct - a.usedPct)[0];
    details.hidden = !tight;
    if (!tight) return;
    const text = `${left(tight)}% of ${of(tight)} left`;
    if (summary.textContent !== text) summary.textContent = text;
    once(box, [windows, u.note], () => [...windows.map(w => h("p", {}, h("b", {}, `${left(w)}% of ${of(w)} left`), w.resetsAt ? reset(w.resetsAt) : "")),
      u.note ? h("p", {}, u.note) : null].filter(Boolean));
  };
}

// loadRoom: the 3D room, loaded when the Office is first opened
export function createApp(token, { loadRoom = url => import(url) } = {}) {
  const $ = id => document.getElementById(id);
  const send = (path, body) => post(path, body, token);
  let all = null, choice = prefs.get("customer", ""), visits = 0, current = "", lastUpdate = 0, offline = false, stream = null;
  let lost = [];                 // failed clicks that can no longer be shown where they happened
  let toastTimer = 0;
  const lists = createLists({ post: send, token, fetch: (url, opts) => fetch(url, opts), onChange: () => draw() });
  const customer = () => (all && all.customers.some(c => c.id === choice) ? choice : "");
  const hold = shield(window, $("main"));
  const sessions = createLives();                // sees every state, also while another view is shown

  const toast = $("toast"), toastText = h("span", {}), undo = h("button", { type: "button" }, "Undo");
  toast.append(toastText, undo);
  const spoken = h("p", { class: "sr", role: "status" });      // always on the page: a box that was hidden may not be read out
  document.body.append(spoken);
  // ten seconds, and never while you are on it
  const hideLater = () => {
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { if (toast.matches(":hover") || toast.contains(document.activeElement)) hideLater(); else toast.hidden = true; }, 10000);
  };
  function say(message, back) {
    toastText.textContent = spoken.textContent = message; toast.hidden = false;
    undo.hidden = !back;
    undo.onclick = () => { if (back() !== false) toast.hidden = true; };     // false: too soon, the offer stays
    hideLater();
  }

  /* The one way a click changes view. The page holds first, then the view changes, with an entry of its own so that
     Back returns; then the question that was asked for, if one was. */
  function open(view, question) {
    hold();
    if (view !== current) history.pushState(null, "", "#" + view);
    go(view);
    if (question && !views.inbox.openQuestion(question)) say("That question is answered or closed already.");
  }

  const ctx = {
    h, post: send, prefs, lists, toast: say, customer, tick, open, hold, sessions, loadRoom,
    get: path => fetch(path, { headers: { "X-Office-Token": token } }),     // for what is not in the state: a screen, a ticket
    state: () => all,
    visits: () => visits,           // how often another customer was chosen
    choose,
    failed(id, text) {
      const c = all && all.customers.find(x => x.id === id);
      lost.push({ text: c ? `${c.name}: ${text}` : text });
      draw();
    },
  };
  const views = { inbox: createInbox(ctx), office: createOfficeView(ctx), work: createWork(ctx), settings: createSettings(ctx) };
  for (const v of Object.values(views)) { v.el.hidden = true; $("main").append(v.el); }

  /* ---------- the header ---------- */
  const select = $("customer"), drawUsage = usage($("usage"));
  function choose(id) { choice = id; prefs.set("customer", choice); visits++; if (all) lists.setState(all, choice); draw(); }
  select.onchange = () => choose(select.value);
  function drawCustomers() {
    select.hidden = !all.customers.length;
    const options = [["", "All customers"], ...all.customers.map(c => [c.id, c.name])];
    once(select, options.map(o => o[0]), () => options.map(([id]) => h("option", { value: id })));
    options.forEach(([id, name], i) => {
      const s = standing(all, lists, id), o = select.options[i];
      const text = s.n || !s.sure ? `${name} (${s.text})` : name;
      if (o.textContent !== text) o.textContent = text;
    });
    if (select.value !== customer()) select.value = customer();
    const here = standing(all, lists, customer()), badge = $("badge"), link = badge.parentNode;
    const text = here.n || !here.sure ? here.text : "";
    if (badge.textContent !== text) badge.textContent = text;
    link.title = here.words; link.setAttribute("aria-label", `Inbox: ${here.words}`);
  }

  /* ---------- the line under the header ---------- */
  const warn = $("warn"), notes = h("div", {}), failures = h("div", { role: "alert" });
  warn.append(notes, failures);
  function drawWarnings() {
    const out = [];
    const since = lastUpdate ? ` Last update ${clock(lastUpdate / 1000)}.` : "";
    if (offline) out.push("Server not reachable." + since);
    else if (lastUpdate && Date.now() - lastUpdate > STALE) out.push("No updates arrive." + since);
    if (all) {
      if (all.herdrError) out.push("Herdr not reachable: terminals missing");
      const id = customer(), tickets = all.workspaces.flatMap(ws => ws.tickets.map(t => ({ t, ws })));
      // the only warning that is about one ticket; the rest is about everyone
      for (const w of all.warnings || []) {
        const about = tickets.filter(x => w.startsWith(x.t.id + " has cost "));
        if (!id) out.push(w);
        else if (!about.length) out.push(w + " (all customers together)");
        else if (about.some(x => x.ws.customer === id)) out.push(w);
      }
    }
    once(notes, out, () => (out.length > 1 ? [h("details", {}, h("summary", {}, `${out[0]} And ${out.length - 1} more.`), ...out.slice(1).map(t => h("p", {}, t)))]
      : out.map(t => h("p", {}, t))));
    const failed = [...lists.failures(), ...lost].map(f => f.text);
    once(failures, failed, () => (failed.length ? [...failed.map(t => h("p", { class: "red" }, t)),
      h("button", { type: "button", class: "link", onclick: () => { hold(); lost = []; lists.dismissFailures(); draw(); } }, "Dismiss")] : []));
    warn.hidden = !out.length && !failed.length;
  }

  /* ---------- views ---------- */
  function title() {
    const text = matchMedia("(max-width: 820px)").matches ? VIEWS[current] : "Agent office";
    if ($("title").textContent !== text) $("title").textContent = text;
  }
  function draw() {
    drawWarnings();
    if (!all || !current) return;
    drawCustomers();
    drawUsage(all.usage);
    views[current].update(all);
  }
  function go(name) {
    const was = current;
    current = viewOf(name) || "inbox";
    if (was && was !== current) views[was].hide?.();
    for (const [id, v] of Object.entries(views)) v.el.hidden = id !== current;
    for (const a of document.querySelectorAll("nav a")) {
      if (a.hash === "#" + current) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    if (location.hash !== "#" + current) history.replaceState(history.state, "", "#" + current);
    title(); draw(); views[current].show();
  }
  addEventListener("hashchange", () => go(location.hash.slice(1)));
  addEventListener("resize", title);

  /* ---------- light and dark ---------- */
  const light = matchMedia("(prefers-color-scheme: light)");
  light.addEventListener("change", () => {
    if (!document.documentElement.dataset.look) document.querySelector('meta[name="theme-color"]').content = light.matches ? "#f7f7f7" : "#17171a";
  });

  /* ---------- live updates ---------- */
  function apply(d) {
    all = d; lastUpdate = Date.now(); offline = false;
    sessions.see(d.terminals || [], !d.herdrError);
    lists.setState(all, choice);
    draw();
  }
  async function tick() {
    try { apply(await (await fetch("/api/state")).json()); }
    catch (e) { offline = true; lists.offline(); draw(); }
  }
  /* The server pushes the state: at once after every agent event, otherwise every 5 seconds.
     A hidden page closes the stream; a stream that goes quiet falls back to asking. */
  function listen() {
    if (stream || document.hidden || !window.EventSource || location.search.includes("nolive")) return;   // ?nolive: ask every 5 s instead
    stream = new EventSource("/api/events");
    stream.onmessage = e => apply(JSON.parse(e.data));
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && stream) { stream.close(); stream = null; }
    else if (!document.hidden) { listen(); if (Date.now() - lastUpdate > 5000) tick(); }
  });
  setInterval(() => {
    drawWarnings();
    if (document.hidden || Date.now() - lastUpdate < (location.search.includes("nolive") ? 4000 : 12000)) return;
    if (stream && stream.readyState === 2) { stream = null; listen(); }
    tick();
  }, 5000);

  const start = prefs.get("start", "auto");
  go(viewOf(location.hash.slice(1)) || viewOf(start) || "inbox");
  tick();
  listen();
  return ctx;
}

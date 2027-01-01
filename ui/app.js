// The shell: the state and its live updates, the four views, the header and the line under it.

import { h, post, prefs, clock, once } from "./dom.js";
import { createLists } from "../followups.js";
import { createInbox, standing } from "./inbox.js";
import { shield } from "./guard.js";
import { createLives } from "./send.js";
import { createDiscuss } from "./discuss.js";
import { createWork } from "./work.js";
import { createOfficeView } from "./office.js";
import { createSettings } from "./settings.js";
import { setBadge } from "./push.js";

const VIEWS = { inbox: "Inbox", office: "Office", work: "Work", settings: "Settings" };
// links in old pushes and bookmarks keep working
const OLD = { needs: "inbox", followups: "inbox", board: "work", today: "work" };
const viewOf = name => (VIEWS[name] ? name : OLD[name] || "");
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
// build: the version of the office this page was loaded from
export function createApp(token, { loadRoom = url => import(url), build = "" } = {}) {
  const $ = id => document.getElementById(id);
  let sending = 0;               // clicks on their way to the server
  const send = async (path, body) => { sending++; try { return await post(path, body, token); } finally { sending--; } };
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
     Back returns; then what was asked for, if anything was: a question in the Inbox, the address of a session in Work,
     the id of a customer in Settings, or the { item } or { ticket } that a discussion is about. */
  function open(view, what) {
    hold();
    if (view !== current) history.pushState(null, "", "#" + view);
    go(view);
    // under all customers there is no card to name: the focus goes to the heading
    if (view === "settings" && what !== undefined) return views.settings.focus(what);
    if (!what) return;
    if (what.item || what.ticket) {
      if (!(what.item ? views.inbox.openItem(what.item) : views.work.openTicket(what.ticket))) say("That is not on the list any more.");
      return;
    }
    if (view !== "work") openQuestion(what);
    else if (!views.work.openSession(what)) say("That session has ended.");
  }
  function openQuestion(id) { if (!views.inbox.openQuestion(id)) say("That question is answered or closed already."); }

  const ctx = {
    post: send, prefs, lists, toast: say, customer, tick, open, hold, sessions, loadRoom,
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
  ctx.discuss = createDiscuss(ctx);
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
    // on the icon always that of all customers, as in a push; also when a list is not complete, but not while they are being read
    const total = customer() ? standing(all, lists, "") : here;
    if (!total.reading) setBadge(total.n);
    link.title = here.words; link.setAttribute("aria-label", `Inbox: ${here.words}`);
  }

  /* ---------- the line under the header ---------- */
  const warn = $("warn"), notes = h("div", {}), failures = h("div", { role: "alert" });
  warn.append(notes, failures);
  function drawWarnings() {
    const out = [];
    const since = lastUpdate ? ` Last update ${clock(lastUpdate / 1000)}.` : "";
    if (outdated) out.push(outdated);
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
  // "#inbox/<id>", from a push, opens that question; before the first state it has to wait
  let wanted = "";
  function goTo(address, otherwise = "") {
    const [view, question] = address.split("/");
    go(viewOf(view) || otherwise);
    wanted = current === "inbox" && question || "";
    if (!all || !wanted) return;
    if (isOpen(wanted)) openWanted(); else tick();        // newer than this page: a tap on a notification wakes it up
  }
  const isOpen = id => all.questions.open.some(q => q.id === id);
  function openWanted() { const id = wanted; wanted = ""; if (id && current === "inbox") openQuestion(id); }
  // the tap on a notification while the app is open, from sw.js: as a link does, but without loading anything again
  navigator.serviceWorker?.addEventListener("message", e => {
    const hash = String(e.data?.navigate || "");
    if (!/^#inbox(\/[0-9a-f]+)?$/.test(hash)) return;
    hold();
    if (current !== "inbox") history.pushState(null, "", "#inbox");
    goTo(hash.slice(1));
  });
  addEventListener("hashchange", () => goTo(location.hash.slice(1)));
  addEventListener("resize", title);

  /* ---------- a screen that folds ---------- */
  // What you are typing in can end up under the bottom bar or above the top when the screen changes width.
  const inView = () => {
    if (!matchMedia("(pointer: coarse)").matches) return;
    const at = document.activeElement;
    if (at && ["TEXTAREA", "INPUT", "SELECT"].includes(at.tagName)) at.scrollIntoView({ block: "nearest" });
  };
  matchMedia("(max-width: 820px)").addEventListener("change", inView);        // after the views have moved
  let width = globalThis.innerWidth;
  addEventListener("resize", () => {             // opened upright to closed crosses no line; a height alone is not a fold
    if (globalThis.innerWidth !== width) inView();
    width = globalThis.innerWidth;
  });

  /* ---------- light and dark ---------- */
  const light = matchMedia("(prefers-color-scheme: light)");
  light.addEventListener("change", () => {
    if (!document.documentElement.dataset.look) document.querySelector('meta[name="theme-color"]').content = light.matches ? "#f7f7f7" : "#17171a";
  });

  /* ---------- loading the page again: the button of the installed app, and by itself after an update ---------- */
  const memory = { get: k => { try { return sessionStorage.getItem("office." + k); } catch (e) { return null; } },
                   set: (k, v) => { try { sessionStorage.setItem("office." + k, v); } catch (e) {} } };
  const reloadButton = $("reload");
  let reloading = false, outdated = "";
  let again = memory.get("again") === "1";     // this page was loaded by reload(): a tap may still be on its way
  memory.set("again", "");
  const remembers = memory.get("again") === "";
  reloadButton.hidden = !(navigator.standalone || matchMedia("(display-mode: standalone)").matches);
  reloadButton.onclick = () => reload(false);
  const inField = at => !!at && (at.tagName === "TEXTAREA" || (at.tagName === "INPUT" && at.type !== "checkbox"));
  const typing = () => inField(document.activeElement) || ctx.discuss.typed() || Object.values(views).some(v => v.typed?.());

  async function reload(byItself) {
    if (reloading) return;
    reloading = true; reloadButton.setAttribute("aria-busy", "true");
    // a half-typed answer comes along; the rest of what you typed does not
    const lost = () => !views.inbox.keep() || views.work.typed() || views.settings.typed() || ctx.discuss.typed();
    let there = true, agreed = false;
    const ready = () => !sending && (byItself ? !typing() && views.inbox.keep() : !lost() || agreed);
    // An app without a browser around it cannot leave an error page, so the last thing before loading is: is the
    // office there? What you typed or pressed during that look starts it over.
    while (there) {
      while (!byItself && sending) await new Promise(done => setTimeout(done, 100));
      if (!ready()) {
        if (byItself || !confirm("What you typed and did not send or save will be lost. Reload all the same?")) break;
        agreed = true;
      }
      there = false;
      try { there = (await fetch("/", { cache: "no-store", signal: AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined })).ok; } catch (e) {}
      if (!there || !ready()) continue;
      const question = current === "inbox" && views.inbox.question();
      if (question) history.replaceState(history.state, "", "#inbox/" + question);
      memory.set("again", "1");
      if (byItself) memory.set("build", all.build);
      location.reload();
      return;                                  // it turns until the new page is there
    }
    reloading = false; reloadButton.removeAttribute("aria-busy");
    if (!there && !byItself) say("The office cannot be reached. This page stays as it is.");
  }
  // The office was updated and this page is still the old one: it loads itself again, once, and never over what you typed.
  function renew() {
    const was = outdated;
    outdated = "";
    if (build && all.build && all.build !== build) {
      if (!remembers || memory.get("build") === all.build) outdated = "The office was updated. Reload this page.";
      else if (typing()) outdated = "The office was updated. This page reloads when what you typed is sent or cleared.";
      else if (!sending) reload(true);
    }
    if (!was !== !outdated) hold();            // that line comes or goes above everything you can press
  }

  /* ---------- live updates ---------- */
  function apply(d) {
    all = d; lastUpdate = Date.now(); offline = false;
    sessions.see(d.terminals || [], !d.herdrError);
    lists.setState(all, choice);
    renew();
    draw();
    if (again) { again = false; hold(); }
    if (wanted && isOpen(wanted)) openWanted();
  }
  async function tick() {
    const asked = wanted;                      // one that is not in an answer from after the tap is closed by now
    try { apply(await (await fetch("/api/state")).json()); if (asked && asked === wanted) openWanted(); }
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
    else if (!document.hidden) { views.settings.wake(); listen(); tick(); }       // also an app that was asleep: the office may be another one by now
  });
  setInterval(() => {
    drawWarnings();
    if (document.hidden || Date.now() - lastUpdate < (location.search.includes("nolive") ? 4000 : 12000)) return;
    if (stream && stream.readyState === 2) { stream = null; listen(); }
    tick();
  }, 5000);

  document.addEventListener("touchstart", () => {}, { passive: true });      // without a listener iOS shows no :active
  goTo(location.hash.slice(1), viewOf(prefs.get("start", "auto")));
  tick();
  listen();
  views.settings.wake();
  return ctx;
}

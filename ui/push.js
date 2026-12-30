// The notifications of the app on this device: turning them on and off, and what Settings shows of them.
// They never turn on by themselves, and the browser asks for permission only on a tap on "Turn on".

import { h, place, ago, clock, prefs } from "./dom.js";

const WORKER = "/sw.js";
const bytes = key => Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
const same = (buffer, key) => {
  const a = new Uint8Array(buffer || 0), b = bytes(key);
  return a.length === b.length && a.every((x, i) => x === b[i]);
};
const agent = () => navigator.userAgent || "";
const isPad = () => /iPad/.test(agent()) || (/Macintosh/.test(agent()) && navigator.maxTouchPoints > 1);
const isApple = () => /iPhone|iPod/.test(agent()) || isPad();
const installed = () => !!navigator.standalone || matchMedia("(display-mode: standalone)").matches;
const deviceName = () => (isPad() ? "iPad" : (agent().match(/iPhone|Android|Windows|Mac|Linux/) || ["Device"])[0]);
// not serviceWorker.ready: after off and on again that still names the one that is gone
const started = reg => new Promise((done, fail) => {
  const worker = reg.active || reg.waiting || reg.installing;
  const look = () => { if (reg.active) done(reg); else if (!worker || worker.state === "redundant") fail(new Error("no worker")); };
  if (!reg.active) worker?.addEventListener("statechange", look);
  look();
});
const able = () => !!navigator.serviceWorker && !!globalThis.PushManager && !!globalThis.Notification;

// changed(any): whether any device is on, each time that is known
export function createPush(ctx, changed = () => {}) {
  let office = null, failed = "";                 // the office's answer, and why there is none
  let shown = "";                                 // the state that the page shows
  let busy = "", said = {};                       // what is going on, and { at, good, text } of the last tap
  let line = Promise.resolve();                   // one thing at a time: opening the app and a tap can meet
  const inTurn = job => (line = line.then(job, job));
  // the id the office gave this device; there is one only while notifications are on here
  const id = () => prefs.get("push", ""), keep = value => prefs.set("push", value);
  const demo = () => !!office?.demo;
  // the demo shows any state: ?push=home, blocked, missing, unable or failed
  const played = () => (demo() ? new URLSearchParams(location.search).get("push") || "" : "");

  const registration = async () => (able() ? await navigator.serviceWorker.getRegistration("/") : null);
  const subscription = async () => { try { return await (await registration())?.pushManager.getSubscription() || null; } catch (e) { return null; } };

  async function ask() {
    const sub = await subscription();
    const r = await ctx.post("/api/push", { endpoint: sub ? sub.endpoint : "", id: id() });
    if (!r.ok) { failed = r.error || "Failed"; return null; }
    office = r; failed = "";
    if (r.this && !r.demo && sub && id() !== r.this.id) keep(r.this.id);         // this browser forgot it, the office did not
    return sub;
  }

  // Gives the office an address of this device, a new one each time: the old one can be dead.
  async function subscribe() {
    let sent = { endpoint: "demo", keys: {} };
    if (!demo()) {
      const manager = (await started(await navigator.serviceWorker.register(WORKER, { scope: "/", updateViaCache: "none" }))).pushManager;
      await (await manager.getSubscription())?.unsubscribe();
      sent = (await manager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(office.key) })).toJSON();
    }
    const r = await ctx.post("/api/push/subscribe", { endpoint: sent.endpoint, keys: sent.keys, name: deviceName(), was: id() });
    if (r.ok) keep(r.id);
    return r;
  }
  async function leave() {
    keep("");
    if (demo()) return;
    const reg = await registration();
    try { await (await reg?.pushManager.getSubscription())?.unsubscribe(); } catch (e) {}
    await reg?.unregister();
  }

  /* When the app opens: a device that is on, and that the office cannot reach any more, is registered again. Only
     with the permission it has; not when it was removed from the list, in Settings on another device. */
  async function renew() {
    if (!id() || !able() || Notification.permission !== "granted") return;
    try {
      const sub = await ask();
      if (failed || demo()) return;
      if (office.removed && !office.this) { await leave(); return; }
      if (!office.key) return;
      if (!sub || !office.this || !same(sub.options?.applicationServerKey, office.key)) { await subscribe(); await ask(); }
      else await navigator.serviceWorker.register(WORKER, { scope: "/", updateViaCache: "none" });      // the one of this office, after an update
    } catch (e) {}                                // Settings shows how it stands; the next time it is tried again
  }
  const look = async () => { try { await ask(); } catch (e) { failed = "Failed"; } };
  // what kept it from working can be put right elsewhere: with Settings in front that shows when he comes back
  const wake = () => inTurn(async () => {
    await renew();
    if (visible(el)) await look();
    if (!busy && said.at === "this" && state() !== shown) said = {};         // the last result is about how it was
    draw();
  });

  /* ---------- the taps ---------- */
  const visible = node => node.isConnected && !!node.offsetParent;
  /* at: the part whose line says what came of it. next(): where the focus goes, the first of these that shows. A button that
     is busy is not disabled, because that drops the focus; it comes back only when it is not somewhere else by now. */
  const tap = (name, at, job, next) => async () => {
    if (busy) return;
    const from = document.activeElement, was = shown;
    busy = name; said = { at }; draw();
    let answer;
    try { answer = await job(was); } catch (e) { answer = { text: "That did not work. Try again." }; }
    try { await inTurn(ask); } catch (e) {}
    busy = ""; said = { at, ...(typeof answer === "function" ? answer() : answer) };
    draw();
    if (document.activeElement === from || document.activeElement === document.body) [...next(), title].find(visible)?.focus();
  };
  const turnOn = tap("on", "this", async () => {
    // first of all: a browser asks only right after a tap
    const answer = demo() ? "granted" : await Notification.requestPermission();
    if (answer !== "granted") return { text: `Not turned on: ${answer === "denied" ? "notifications are blocked." : "the question for permission was closed."}` };
    const r = await inTurn(subscribe);
    return r.ok ? { good: true, text: "Turned on." } : { text: "Not turned on: " + r.error };
  }, () => [testButton, onButton, againButton]);
  const turnOff = tap("off", "this", async () => {
    const was = office?.this?.id || id();
    await inTurn(leave);
    const r = await ctx.post("/api/push/remove", { id: was });
    return r.ok ? { good: true, text: "Turned off." } : { text: "Off on this device. The office was not told: " + r.error };
  }, () => [onButton, againButton]);
  const test = tap("test", "this", async () => {
    const r = await ctx.post("/api/push/test", { id: office.this.id });
    return r.ok ? { good: true, text: "Sent. It should show within a few seconds." }
      : () => ({ text: r.error === office?.this?.lastError ? "The test did not arrive." : r.error });      // the sentence above has the reason
  }, () => [testButton, onButton, againButton]);
  const check = tap("check", "this", async was =>
    () => (AGAIN.includes(state()) ? { text: `Checked at ${clock(Date.now() / 1000)}${state() === was ? ": nothing changed" : ""}.` }
      : { good: true, text: "That is solved." + (state() === "off" ? " You can turn them on here." : "") }),
  () => [againButton, onButton, testButton]);

  /* ---------- Settings ---------- */
  const AGAIN = ["blocked", "missing", "broken", "unknown"];         // what he puts right elsewhere
  function state() {
    if (!office) return failed ? "unknown" : "reading";
    if (played()) return played();
    if (!demo()) {
      if (isApple() && !installed()) return "home";
      if (!able()) return "unable";
      if (Notification.permission === "denied") return "blocked";
    }
    if (office.missing) return "missing";
    if (office.error) return "broken";
    if (!office.this) return "off";
    return office.this.lastError ? "failed" : "on";
  }
  const words = {
    reading: () => "One moment…",
    unknown: () => `The office did not say how it stands: ${failed}`,
    on: () => "On. This device tells you when an agent asks something.",
    off: () => "Off. Turn it on to be told on this device when an agent asks something.",
    home: () => "On an iPhone this works only from the Home Screen. In Safari, tap Share (it can be behind the … button), then Add to Home Screen, and open the office from its icon.",
    unable: () => "This browser cannot receive notifications.",
    blocked: () => (isApple() || demo() ? "Blocked on this device. Allow them in the iPhone's Settings, under Notifications, Office."
      : "Blocked in this browser. Allow notifications for this page in the browser's settings."),
    missing: () => "One package is missing. Run this in the office's folder, on the computer that runs it:",
    broken: () => `This does not work now: ${office.error}`,
    failed: () => `On, but the last one did not arrive. ${office.this?.lastError || "The push service did not answer in time."} Send a test to try again.`,
  };
  // a line for what came of a tap: it stays on the page while it is empty, else a screen reader may miss the text
  const status = () => h("p", { role: "status" });
  const title = h("h3", { tabindex: "-1" }, "This device");
  const now = h("p", {}), note = h("p", { class: "mid" }), command = h("p", {}, h("code", {})), result = status();
  const onButton = h("button", { type: "button", class: "b main", onclick: turnOn }, "Turn on");
  const testButton = h("button", { type: "button", class: "b", onclick: test }, "Send a test");
  const againButton = h("button", { type: "button", class: "b", onclick: check }, "Check again");
  const offButton = h("button", { type: "button", class: "b soft", onclick: turnOff }, "Turn off");
  const buttons = h("div", { class: "do" }, onButton, testButton, againButton, offButton);

  const rows = new Map(), list = h("div", {}), others = h("h3", { tabindex: "-1" }, "Other devices"), removed = status();
  function row(d) {
    const name = h("span", {}), when = h("small", {}), error = h("small", { class: "err" });
    const remove = h("button", { type: "button", class: "b soft" }, "Remove");
    remove.onclick = () => {
      const at = office.others.findIndex(x => x.id === d.id);
      ctx.hold();                                 // the devices below move up under the pointer
      return tap("remove", "others", async () => {
        const r = await ctx.post("/api/push/remove", { id: d.id });
        return r.ok ? { good: true, text: `${d.name} removed. It gets no notifications until you turn them on there again.` } : { text: `${d.name} was not removed: ${r.error}` };
      }, () => [remove, rows.get(office.others[at]?.id)?.remove, others].filter(Boolean))();
    };
    name.append(d.name, when, error);
    return { el: h("div", { class: "set" }, name, remove), remove, when, error };
  }

  const box = h("input", { type: "checkbox", onchange: async () => {
    const on = box.checked, r = await ctx.post("/api/push/detail", { on });
    if (r.ok) office = { ...office, detail: on }; else box.checked = !on;
    said = { at: "all", good: r.ok, text: r.ok ? "Saved." : "Not saved: " + r.error };
    draw();
  } });
  const shows = h("small", {}), saved = status();
  const detail = h("div", {}, h("h3", {}, "All devices"), h("label", { class: "set" }, h("span", {}, "Show the question in the notification", shows), box));
  const el = h("div", { class: "push" }, title, h("div", { class: "block" }, now, note, command, buttons, result), others, list, removed, detail, saved);

  const set = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  const added = d => new Date(d.added * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
  function draw() {
    const is = shown = state(), on = is === "on" || is === "failed", at = ctx.state()?.now || Date.now() / 1000;
    set(now, words[is] ? words[is]() : ""); now.className = is === "failed" || is === "broken" || is === "unknown" ? "err" : "";
    set(note, office?.note || ""); note.hidden = !note.textContent;
    command.hidden = is !== "missing"; set(command.firstChild, office?.command || "");
    onButton.hidden = is !== "off"; testButton.hidden = offButton.hidden = !on; againButton.hidden = !AGAIN.includes(is);
    // a device that is on can always be turned off, also when the package or the permission is gone
    if (office?.this && !demo()) offButton.hidden = false;
    buttons.hidden = [onButton, testButton, againButton, offButton].every(b => b.hidden);
    const devices = office?.others || [];
    others.hidden = list.hidden = !devices.length;
    for (const known of rows.keys()) if (!devices.some(d => d.id === known)) rows.delete(known);
    place(list, devices.map(d => {
      if (!rows.has(d.id)) rows.set(d.id, row(d));
      const r = rows.get(d.id), when = `added ${added(d)}, ${d.lastSent ? "last sent " + ago(d.lastSent, at) : "nothing sent yet"}`;
      set(r.when, when); set(r.error, d.lastError); r.error.hidden = !d.lastError;
      r.remove.setAttribute("aria-label", `Remove ${d.name}, ${when}`);
      return r.el;
    }));
    for (const b of [onButton, testButton, againButton, offButton, ...[...rows.values()].map(r => r.remove)])
      if (busy) b.setAttribute("aria-disabled", "true"); else b.removeAttribute("aria-disabled");
    for (const [part, node] of [["this", result], ["others", removed], ["all", saved]]) {
      const mine = said.at === part;
      set(node, !mine ? "" : busy ? (busy === "test" ? "Sending…" : "One moment…") : said.text || "");
      node.className = !node.textContent ? "" : busy ? "mid" : said.good ? "good" : "err";       // an empty .err is not shown at all
    }
    detail.hidden = !office;
    if (office) { box.checked = !!office.detail; set(shows, office.detail ? "Also on the lock screen, where others can read it." : "Off: it only says that an agent is waiting for you."); }
    changed(!!office?.this || devices.length > 0);
  }
  draw();

  return {
    el, wake,
    show: () => inTurn(async () => { await look(); draw(); }),
    hide() { said = {}; },
  };
}

// The number on the app's icon, where the browser has one. A page may set it only when it is installed.
export function setBadge(n) {
  try { (n ? navigator.setAppBadge?.(n) : navigator.clearAppBadge?.())?.catch?.(() => {}); } catch (e) {}
}

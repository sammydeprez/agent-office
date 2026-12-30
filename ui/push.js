// The notifications of the app on this device: turning them on and off, and what Settings shows of them.
// They never turn on by themselves, and the browser asks for permission only on a tap on "Turn on".

import { h, once, ago, prefs } from "./dom.js";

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

export function createPush(ctx) {
  let office = null, failed = "";                 // the office's answer, and why there is none
  let busy = "", said = null;                     // what is going on, and { good, text } of the last tap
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
  const wake = () => inTurn(async () => {
    if (!id() || !able() || Notification.permission !== "granted") return;
    try {
      const sub = await ask();
      if (failed || demo()) return;
      if (office.removed && !office.this) { await leave(); return; }
      if (!office.key) return;
      if (!sub || !office.this || !same(sub.options?.applicationServerKey, office.key)) { await subscribe(); await ask(); }
      else await navigator.serviceWorker.register(WORKER, { scope: "/", updateViaCache: "none" });      // the one of this office, after an update
    } catch (e) {}                                // Settings shows how it stands; the next time it is tried again
    draw();
  });

  /* ---------- the taps ---------- */
  const tap = (name, job) => async () => {
    if (busy) return;
    busy = name; said = null; draw();
    try { said = await job(); } catch (e) { said = { text: `That did not work (${e.name || "Error"}). Try again.` }; }
    try { await inTurn(ask); } catch (e) {}
    busy = ""; draw();
  };
  const turnOn = tap("on", async () => {
    // first of all: a browser asks only right after a tap
    const answer = demo() ? "granted" : await Notification.requestPermission();
    if (answer !== "granted") return answer === "denied" ? null : { text: "Not turned on: the question for permission was closed." };
    const r = await inTurn(subscribe);
    return r.ok ? { good: true, text: "Turned on." } : { text: "Not turned on: " + r.error };
  });
  const turnOff = tap("off", async () => {
    const was = office?.this?.id || id();
    await inTurn(leave);
    const r = await ctx.post("/api/push/remove", { id: was });
    return r.ok ? { good: true, text: "Turned off." } : { text: "Off on this device. The office was not told: " + r.error };
  });
  const test = tap("test", async () => {
    const r = await ctx.post("/api/push/test", { id: office.this.id });
    return r.ok ? { good: true, text: "Sent. It should show within a few seconds." } : { text: r.error };
  });

  /* ---------- Settings ---------- */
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
    home: () => "On an iPhone this works only from the Home Screen. In Safari, tap Share, then Add to Home Screen, and open the office from its icon.",
    unable: () => "This browser cannot receive notifications.",
    blocked: () => (isApple() || demo() ? "Blocked on this device. Allow them in the iPhone's Settings, under Notifications, Office."
      : "Blocked in this browser. Allow notifications for this page in the browser's settings."),
    missing: () => "One package is missing. Run this in the office's folder, on the computer that runs it:",
    broken: () => `This does not work now: ${office.error}`,
    failed: () => `On, but the last one did not arrive: ${office.this?.lastError || "The push service did not answer in time."}`,
  };
  const now = h("p", {}), command = h("p", {}, h("code", {})), result = h("p", { role: "status" });
  const onButton = h("button", { type: "button", class: "b main", onclick: turnOn }, "Turn on");
  const testButton = h("button", { type: "button", class: "b", onclick: test }, "Send a test");
  const offButton = h("button", { type: "button", class: "b soft", onclick: turnOff }, "Turn off");
  const buttons = h("div", { class: "do" }, onButton, testButton, offButton);
  const box = h("input", { type: "checkbox", onchange: async () => {
    const on = box.checked, r = await ctx.post("/api/push/detail", { on });
    if (r.ok) office = { ...office, detail: on }; else box.checked = !on;
    said = r.ok ? null : { text: "Not saved: " + r.error };
    draw();
  } });
  const detail = h("label", { class: "set" }, h("span", {}, "Show what it asks", h("small", {}, "For all devices. The lock screen shows it too.")), box);
  const list = h("div", {}), others = h("div", {}, h("h3", {}, "Other devices"), list);
  const el = h("div", { class: "push" }, h("h3", {}, "This device"), h("div", { class: "block" }, now, command, buttons, result), detail, others);
  const remove = d => async () => {
    ctx.hold();                                   // the devices below move up under the pointer
    const r = await ctx.post("/api/push/remove", { id: d.id });
    said = r.ok ? { good: true, text: `${d.name} removed.` } : { text: `${d.name} was not removed: ${r.error}` };
    try { await inTurn(ask); } catch (e) {}
    draw();
  };

  const set = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  function draw() {
    const is = state(), on = is === "on" || is === "failed", at = ctx.state()?.now || Date.now() / 1000;
    set(now, words[is] ? words[is]() : ""); now.className = is === "failed" || is === "broken" || is === "unknown" ? "err" : "";
    command.hidden = is !== "missing"; set(command.firstChild, office?.command || "");
    onButton.hidden = is !== "off"; testButton.hidden = offButton.hidden = !on;
    // a device that is on can always be turned off, also when the package or the permission is gone
    if (office?.this && !demo()) offButton.hidden = false;
    buttons.hidden = onButton.hidden && testButton.hidden && offButton.hidden;
    for (const b of [onButton, testButton, offButton]) b.disabled = !!busy;
    set(result, busy === "test" ? "Sending…" : busy ? "One moment…" : said?.text || "");
    result.hidden = !result.textContent; result.className = busy ? "mid" : said?.good ? "good" : "err";
    detail.hidden = !office; if (office) box.checked = !!office.detail;
    const devices = office?.others || [];
    others.hidden = !devices.length;
    const when = d => (d.lastSent ? "last sent " + ago(d.lastSent, at) : "nothing sent yet");
    once(list, devices.map(d => [d.id, d.name, when(d), d.lastError]), () => devices.map(d => h("div", { class: "set" },
      h("span", {}, d.name, h("small", {}, when(d)), d.lastError ? h("small", { class: "err" }, d.lastError) : null),
      h("button", { type: "button", class: "b soft", "aria-label": `Remove ${d.name}, ${when(d)}`, onclick: remove(d) }, "Remove"))));
  }
  draw();

  return {
    el, wake,
    show: () => inTurn(async () => { try { await ask(); } catch (e) { failed = "Failed"; } draw(); }),
    hide() { said = null; },
  };
}

// The number on the app's icon, where the browser has one. A page may set it only when it is installed.
export function setBadge(n) {
  try { (n ? navigator.setAppBadge?.(n) : navigator.clearAppBadge?.())?.catch?.(() => {}); } catch (e) {}
}

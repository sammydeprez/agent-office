// Just enough of a browser to run the real page in node: elements, the handful of selectors the page asks for,
// and clicks that pass the window's capture listeners first, as in a browser. Time is the test's own.

const simple = text => {
  const out = { tag: "", classes: [], attrs: [] };
  for (const [, tag, cls, name, value] of text.matchAll(/^([a-z0-9]+)|\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]/g)) {
    if (tag) out.tag = tag.toUpperCase(); else if (cls) out.classes.push(cls); else out.attrs.push([name, value]);
  }
  return out;
};
const is = (el, s) => (!s.tag || el.tagName === s.tag) && s.classes.every(c => el.classList.contains(c))
  && s.attrs.every(([n, v]) => el.getAttribute(n) !== null && (v === undefined || el.getAttribute(n) === v));
const matches = (el, selector) => selector.split(",").some(one => {
  const chain = one.trim().split(/\s+/).map(simple);
  let at = el;
  if (!is(at, chain.pop())) return false;
  for (const s of chain.reverse()) {
    do { at = at.parentNode; } while (at && !is(at, s));
    if (!at) return false;
  }
  return true;
});

class Element {
  constructor(tag, doc) {
    Object.assign(this, { tagName: tag.toUpperCase(), doc, childNodes: [], parentNode: null, attributes: {}, dataset: {}, style: {},
      className: "", hidden: false, disabled: false, checked: false, open: false, top: 0, listeners: {}, held: "", chosen: 0 });
    this.classList = {
      contains: c => this.className.split(" ").includes(c),
      add: c => { if (!this.classList.contains(c)) this.className = `${this.className} ${c}`.trim(); },
      remove: c => { this.className = this.className.split(" ").filter(x => x !== c).join(" "); },
      toggle: (c, on = !this.classList.contains(c)) => { this.classList[on ? "add" : "remove"](c); return on; },
    };
  }
  get scrollTop() { return this.scrolled || 0; }
  set scrollTop(v) { this.scrolled = Math.max(0, v); }
  get type() { return this.attributes.type; }
  get children() { return this.childNodes.filter(n => n instanceof Element); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get isConnected() { let at = this; while (at.parentNode) at = at.parentNode; return at === this.doc.documentElement; }
  get offsetParent() { for (let at = this; at; at = at.parentNode) if (at.hidden) return null; return this.parentNode; }
  get textContent() { return this.childNodes.map(n => (n instanceof Element ? n.textContent : n.data)).join(""); }
  set textContent(value) { this.replaceChildren(...(value === "" ? [] : [String(value)])); }
  get options() { return this.children.filter(c => c.tagName === "OPTION"); }
  get selectedIndex() { return this.chosen < this.options.length ? this.chosen : -1; }
  set selectedIndex(i) { this.chosen = i < 0 ? Infinity : i; }
  get value() {
    if (this.tagName === "SELECT") { const o = this.options[this.selectedIndex]; return o ? o.value : ""; }
    if (this.tagName === "OPTION") return this.attributes.value ?? this.textContent;
    return this.held;
  }
  set value(v) {
    if (this.tagName === "SELECT") this.selectedIndex = this.options.findIndex(o => o.value === v);
    else this.held = String(v);
  }
  node(kid) {
    const n = kid instanceof Element || (kid && kid.data !== undefined) ? kid : { data: String(kid), parentNode: null };
    if (n.parentNode) n.parentNode.childNodes.splice(n.parentNode.childNodes.indexOf(n), 1);
    n.parentNode = this;
    return n;
  }
  append(...kids) { for (const k of kids) this.childNodes.push(this.node(k)); }
  insertBefore(kid, before) {
    const n = this.node(kid), at = before ? this.childNodes.indexOf(before) : this.childNodes.length;
    this.childNodes.splice(at, 0, n);
  }
  replaceChildren(...kids) { for (const n of this.childNodes) n.parentNode = null; this.childNodes = []; this.append(...kids); }
  remove() { if (this.parentNode) { this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1); this.parentNode = null; } }
  contains(n) { for (let at = n; at; at = at.parentNode) if (at === this) return true; return false; }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
    if (k === "hidden") this.hidden = true;
    if (k === "value" && this.tagName !== "OPTION") this.held = String(v);
    if (k.startsWith("data-")) this.dataset[k.slice(5)] = String(v);
  }
  getAttribute(k) {
    if (k.startsWith("data-")) return this.dataset[k.slice(5)] ?? null;
    return this.attributes[k] ?? null;
  }
  removeAttribute(k) { delete this.attributes[k]; }
  matches(selector) { return matches(this, selector); }
  closest(selector) { for (let at = this; at; at = at.parentNode) if (matches(at, selector)) return at; return null; }
  querySelectorAll(selector) { return this.children.flatMap(c => [...(matches(c, selector) ? [c] : []), ...c.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  addEventListener(type, f) { (this.listeners[type] ||= []).push(f); }
  focus() { this.doc.activeElement = this; }
  click() { this.doc.click(this); }
  getBoundingClientRect() { return { top: this.top, bottom: this.top + (this.height || 0), left: 0, right: 0, width: 0, height: this.height || 0 }; }
  scrollIntoView() { this.scrolledTo = true; for (let at = this.parentNode; at; at = at.parentNode) if (at.tagName === "SECTION") at.scrollTop = this.scrolls ?? at.scrollTop + 100; }
  showModal() { this.open = true; }
  close() { this.open = false; }
}

const storage = () => {
  const kept = new Map();
  return { getItem: k => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, String(v)), removeItem: k => kept.delete(k),
    key: i => [...kept.keys()][i], get length() { return kept.size; } };
};

/* A fresh page: globals a browser would have. state() answers /api/state, list(customer) /api/followups.
   installed: "app" as other browsers say it, "iphone" as Safari does. session: the sessionStorage of the page before, after a reload.
   push() answers the look at how notifications stand, which is no click and so not in page.posted. device: what
   fakeDevice() below makes, for a browser that knows notifications.
   touch: the pointer is a finger. page.width(phone) folds or unfolds the screen, page.type() types as a person does. */
export function browser({ state, list, settings = () => null, ticket = () => null, hash = "", phone = false, touch = false, installed = "", session = storage(),
  push = () => ({ ok: true, key: "", this: null, others: [] }), device = null }) {
  const doc = {};
  const el = tag => new Element(tag, doc);
  doc.documentElement = el("html");
  doc.body = el("body");
  doc.documentElement.append(doc.body);
  const ids = {};
  for (const [id, tag] of [["title", "b"], ["badge", "i"], ["usage", "div"], ["customer", "select"], ["reload", "button"], ["warn", "div"], ["main", "main"], ["toast", "div"]]) {
    ids[id] = el(tag);
    doc.body.append(ids[id]);
  }
  const meta = el("meta"), widths = [];
  Object.assign(doc, { createElement: el, activeElement: doc.body, getElementById: id => ids[id] || null, hidden: false,
    addEventListener(type, f) { page.heard.push([type, f]); },
    querySelector: s => (s.startsWith("meta") ? meta : null), querySelectorAll: () => [] });

  const window = { listeners: [], addEventListener(type, f) { this.listeners.push([type, f]); } };
  const posted = [], history = { state: null, entries: [], pushState(s, t, url) { this.state = s; this.entries.push(url || "(item)"); if (url) location.hash = url; },
    replaceState(s, t, url) { this.state = s; if (url) location.hash = url; }, backs: 0, back() { this.backs++; } };
  const location = { hash, search: "?nolive", reload: () => { page.reloads++; } };
  const page = { document: doc, ids, window, history, location, posted, answer: { ok: true }, clock: 1_000_000, reloads: 0, got: [], heard: [], down: false, session };
  ids.reload.hidden = true;
  Object.defineProperty(globalThis, "navigator", { value: { standalone: installed === "iphone", ...device?.navigator }, configurable: true });
  for (const name of ["PushManager", "Notification"]) { delete globalThis[name]; if (device) globalThis[name] = device[name]; }

  const real = globalThis.setTimeout;
  Object.assign(globalThis, {
    document: doc, window, history, location, localStorage: storage(), sessionStorage: session,
    addEventListener: (type, f) => { page.heard.push([type, f]); }, confirm: () => true,
    matchMedia: query => ({
      get matches() {
        return query.includes("standalone") ? installed === "app" : query.includes("pointer: coarse") ? touch : query.includes("max-width") && phone;
      },
      addEventListener(type, f) { if (query.includes("max-width")) widths.push(f); },
    }),
    MutationObserver: class { observe() {} },
    setInterval: () => 0,
    setTimeout: Object.assign((f, ms) => { const t = real(f, ms); t.unref?.(); return t; }, { real }),
    fetch: async (url, opts) => {
      if (page.down) throw new Error("no connection");
      if (page.slow && opts && opts.method === "POST") await page.slow;
      page.got.push(url);
      if (url === "/api/push") { const said = push(JSON.parse(opts.body)); return { ok: true, json: async () => said }; }
      if (opts && opts.method === "POST") { posted.push([url, JSON.parse(opts.body)]); const said = page.answer; return { ok: true, json: async () => said }; }
      const q = new URL(url, "http://x").searchParams;
      const body = await (url.startsWith("/api/state") ? state() : url.startsWith("/api/followups/item") ? { messages: [] }
        : url.startsWith("/api/followups/settings") ? settings(q.get("customer"))
        : url.startsWith("/api/followups") ? list(q.get("customer")) : url.startsWith("/api/ticket") ? ticket(q.get("id")) : {});
      return { ok: body != null, json: async () => structuredClone(body) };
    },
  });
  Date.now = () => page.clock;

  doc.click = target => page.click(target);
  // blurs: a field the browser takes the focus from before the page hears of the new width, as Chrome sometimes does
  page.width = (narrow, blurs) => {
    phone = narrow;
    if (blurs) {
      doc.activeElement = doc.body;
      for (let at = blurs; at; at = at.parentNode) for (const f of at.listeners.focusout || []) f({ type: "focusout", target: blurs });
    }
    for (const f of widths) f({ matches: narrow }); page.fire("resize");
  };
  page.key = (key, target = doc.activeElement) => { for (const [t, f] of window.listeners) if (t === "keydown") f({ type: "keydown", key, target }); };
  // another view by its link in the bottom bar, or an address: the browser says both popstate and hashchange
  page.link = hash => {
    history.state = null; location.hash = hash;
    page.fire("popstate"); page.fire("hashchange");
  };
  page.type = (field, text) => {
    field.focus(); field.value = text; field.oninput?.({ target: field });
    for (let at = field; at; at = at.parentNode) for (const f of at.listeners.input || []) f({ type: "input", target: field });
  };
  page.fire = type => { for (const [t, f] of page.heard) if (t === type) f({ type }); };
  page.settle = async () => { for (let i = 0; i < 20; i++) await new Promise(done => setImmediate(done)); };
  /* One click, as a browser makes it: the window's capture listeners see each step first. false: it was swallowed. */
  page.click = target => {
    let through = true;
    for (const type of ["pointerdown", "mousedown", "pointerup", "click"]) {
      let stopped = false;
      const e = { type, target, detail: 1, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; },
        stopImmediatePropagation() { stopped = true; }, stopPropagation() { stopped = true; } };
      for (const [t, f] of window.listeners) if (t === type && !stopped) f(e);
      if (type !== "click") continue;
      through = !stopped && !e.defaultPrevented;
      if (through && !target.disabled) { target.focus(); target.onclick?.(e); }
    }
    return through;
  };
  // the buttons under a node, shown ones only, by their words
  page.buttons = (within, text) => within.querySelectorAll("button").filter(b => b.offsetParent && (text instanceof RegExp ? text.test(b.textContent) : b.textContent === text));
  page.view = name => ids.main.children.find(v => v.getAttribute("id") === `view-${name}`);
  page.shown = () => ids.main.children.find(v => !v.hidden).getAttribute("id").replace("view-", "");
  return page;
}

/* A browser that can receive notifications. log: what it was asked to do, in order. sub: the address it has. */
export function fakeDevice({ permission = "default", answer = "granted", ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X)", sub = null } = {}) {
  const log = [], heard = [];
  let made = 0;
  const subscription = (endpoint, key) => ({ endpoint, options: { applicationServerKey: key }, toJSON: () => ({ endpoint, keys: { p256dh: "p", auth: "a" } }),
    unsubscribe: async () => { log.push("unsubscribe"); device.sub = null; return true; } });
  const manager = { getSubscription: async () => device.sub,
    subscribe: async ({ userVisibleOnly, applicationServerKey }) => {
      log.push("subscribe");
      if (!userVisibleOnly || device.Notification.permission !== "granted") throw Object.assign(new Error("no"), { name: "NotAllowedError" });
      return device.sub = subscription(`https://web.push.apple.com/new${++made}`, applicationServerKey.buffer);
    } };
  const registration = { active: {}, pushManager: manager, unregister: async () => { log.push("unregister"); device.registered = false; } };
  const device = { log, sub: null, registered: false,
    PushManager: class {},
    Notification: { permission, requestPermission: async () => { log.push("asked"); return device.Notification.permission = answer; } },
    navigator: { userAgent: ua, serviceWorker: {
      register: async url => { log.push("register " + url); device.registered = true; return registration; },
      getRegistration: async () => (device.registered ? registration : undefined),
      addEventListener: (type, f) => heard.push([type, f]) } },
    tell: data => { for (const [type, f] of heard) if (type === "message") f({ data }); } };
  if (sub) { device.registered = true; device.sub = subscription(sub.endpoint, sub.key); }
  return device;
}

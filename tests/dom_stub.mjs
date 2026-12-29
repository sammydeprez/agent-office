// As much of a DOM as createFollowups uses, so that its behaviour can be tried without a browser.

class Text {
  constructor(data) { this.data = String(data); this.parentNode = null; }
  get textContent() { return this.data; }
}

const PART = /^([a-z0-9]+)|^\.([\w-]+)|^\[([\w-]+)(?:="([^"]*)")?\]|^:not\(([^)]*)\)/;
function matches(el, selector) {
  for (let rest = selector; rest;) {
    const m = PART.exec(rest);
    if (!m) throw new Error("the stub does not know the selector " + selector);
    const [all, tag, cls, attr, value, not] = m;
    if (tag && el.tag !== tag) return false;
    if (cls && !el.className.split(" ").includes(cls)) return false;
    if (attr && (value === undefined ? !el.attrs.has(attr) : el.getAttribute(attr) !== value)) return false;
    if (not !== undefined && matches(el, not)) return false;
    rest = rest.slice(all.length);
  }
  return true;
}

class Element {
  constructor(tag) {
    Object.assign(this, { tag, attrs: new Map(), childNodes: [], parentNode: null, className: "", title: "", value: "", checked: false,
      style: {}, scrollLeft: 0, clientWidth: 0, offsetWidth: 0 });
    this.classList = { toggle: (name, on) => {
      const rest = this.className.split(" ").filter(c => c && c !== name);
      this.className = (on ? [...rest, name] : rest).join(" ");
    } };
    const attrs = this.attrs;
    this.dataset = new Proxy({}, { get: (_, key) => attrs.get("data-" + key) });
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  get hidden() { return this.attrs.has("hidden"); }
  set hidden(on) { if (on) this.setAttribute("hidden", ""); else this.removeAttribute("hidden"); }
  get disabled() { return this.attrs.has("disabled"); }
  set disabled(on) { if (on) this.setAttribute("disabled", ""); else this.removeAttribute("disabled"); }

  get children() { return this.childNodes.filter(n => n instanceof Element); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get textContent() { return this.childNodes.map(n => n.textContent).join(""); }
  set textContent(text) { this.replaceChildren(...(text === "" ? [] : [text])); }
  take(node) {
    const kid = typeof node === "object" ? node : new Text(node);
    if (kid.parentNode) kid.parentNode.childNodes.splice(kid.parentNode.childNodes.indexOf(kid), 1);
    kid.parentNode = this;
    return kid;
  }
  append(...nodes) { for (const n of nodes) { const kid = this.take(n); this.childNodes.push(kid); } }
  replaceChildren(...nodes) { for (const n of this.childNodes) n.parentNode = null; this.childNodes = []; this.append(...nodes); }
  insertBefore(node, before) {
    const kid = this.take(node), at = before ? this.childNodes.indexOf(before) : this.childNodes.length;
    this.childNodes.splice(at, 0, kid);
  }
  after(node) { const p = this.parentNode; p.insertBefore(node, p.childNodes[p.childNodes.indexOf(this) + 1] || null); }
  remove() { if (this.parentNode) { this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1); this.parentNode = null; } }

  contains(node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; }
  get isConnected() { return document.body.contains(this); }
  closest(selector) { for (let n = this; n; n = n.parentNode) if (matches(n, selector)) return n; return null; }
  querySelectorAll(selector) { return this.children.flatMap(c => [...(matches(c, selector) ? [c] : []), ...c.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }

  focus() { document.activeElement = this; }
  addEventListener() {}
  scrollIntoView() {}
  getBoundingClientRect() { return { left: 0 }; }
  click() { if (!this.disabled && this.onclick) this.onclick(); }
}

export function install() {
  const body = new Element("body"), byId = new Map();
  const document = {
    body, activeElement: body, hidden: false,
    createElement: tag => new Element(tag),
    getElementById(id) {
      if (!byId.has(id)) { const el = new Element("div"); body.append(el); byId.set(id, el); }
      return byId.get(id);
    },
  };
  globalThis.document = document;
  return document;
}

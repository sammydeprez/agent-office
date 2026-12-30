// Discuss: talk one item or ticket over with a new session, before anything is built. The same button and form in the
// Inbox and in the ticket reader. Only your own words go to the server: it reads the item or the ticket itself.

import { h, once } from "./dom.js";

const FIRST = "Let's discuss this.";
const same = (a, b) => (a.item ? !!b.item && a.item.customer === b.item.customer && a.item.id === b.item.id
  : !!b.ticket && a.ticket.ws === b.ticket.ws && a.ticket.id === b.ticket.id);
const set = (node, value) => { if (node.textContent !== value) node.textContent = value; };

export function createDiscuss(ctx) {
  const forms = new Map();                   // item or ticket -> what its form holds, kept while the page is open
  let gone = "";                             // the item that closed while you read it: what you typed for it still shows
  const keyOf = about => JSON.stringify(about.item ? ["item", about.item.customer, about.item.id] : ["ticket", about.ticket.ws, about.ticket.id]);
  const talk = about => (ctx.state()?.discussions || []).find(t => same(about, t));
  const answer = t => t && ctx.state().questions.open.find(q => q.address === t.address);
  // text: null until you change what stands there
  const written = f => (f && f.text && f.text.trim() ? f.text : "");
  const listed = ({ customer, id }) => ["waiting_on_you", "to_do", "waiting_on_them", "news"].some(p => ctx.lists.items(p, customer).some(i => i.id === id));

  /* The button and the form of one item or ticket.
     about: { item: { customer, id } } or { ticket: { ws, id } }; title: how a failure names it; repos(): [[path, name]] to choose from;
     locked(): nothing may be sent now; moved(): something was sent; shown(): it can be seen; leave(): what to close before another view opens. */
  function part({ about, customer, title, repos, locked, moved = () => {}, shown = () => true, leave = () => {} }) {
    const key = keyOf(about);
    if (!forms.has(key)) forms.set(key, { about, open: false, text: null, repo: "", starting: false, started: false, error: "" });
    const f = forms.get(key);
    const button = h("button", { type: "button", class: "b soft" }, "Discuss");
    const repo = h("select", { "aria-label": "Repo" }), repoLabel = h("label", {}, "Repo", repo);
    const area = h("textarea", {}), start = h("button", { type: "button", class: "b main" }, "Start"), cancel = h("button", { type: "button", class: "b soft" }, "Cancel");
    const err = h("p", { class: "err", role: "alert" }), note = h("p", { class: "mid", role: "status" });
    const form = h("div", { class: "form", role: "group", "aria-label": "Discuss" }, repoLabel, h("label", {}, "Message", area), h("div", { class: "do" }, start, cancel));
    const box = h("div", { class: "discuss" }, form, err, note);
    let busy = false;
    area.value = f.text ?? FIRST;

    function draw() {
      const t = talk(about), list = repos(), can = !!ctx.state()?.canStart && !!list.length, q = answer(t);
      const open = f.open && can && (!t || f.starting);
      if (q) f.started = false;                // a state from before the start can still come in: that ends nothing
      button.hidden = !t && !can;
      set(button, t && !f.starting ? "Open discussion" : "Discuss");
      if (t && !f.starting) button.removeAttribute("aria-expanded"); else button.setAttribute("aria-expanded", String(open));
      form.hidden = !open;
      once(repo, list, () => [["", "Choose a repo"], ...list].map(([value, text]) => h("option", { value }, text)));
      // nothing is chosen for you but the only repo, or that of the last discussion
      const has = path => list.some(r => r[0] === path), last = ctx.prefs.get("discuss.repo." + customer, "");
      const want = list.length === 1 ? list[0][0] : f.repo ? (has(f.repo) ? f.repo : "") : has(last) ? last : "";
      if (repo.value !== want) repo.value = want;
      repoLabel.hidden = list.length < 2;
      set(start, f.starting ? "Starting…" : "Start");
      start.disabled = f.starting || busy;
      cancel.disabled = repo.disabled = area.disabled = f.starting;
      set(err, f.error);
      set(note, f.started && t ? "Started. The answer comes to your Inbox." : "");
      box.hidden = !open && !f.error && !note.textContent;
    }
    function close() {
      f.open = false; f.error = "";
      draw();
      button.focus({ preventScroll: true });
    }
    button.onclick = () => {
      const t = talk(about);
      if (t && !f.starting) {
        const q = answer(t);
        leave();
        return q ? ctx.open("inbox", q.id) : ctx.open("work", t.address);
      }
      if (f.starting) return;
      if (f.open) return close();
      ctx.hold();                              // the form pushes away what was under the pointer
      f.open = true; f.error = "";
      draw();
      box.scrollIntoView({ block: "nearest" });
      area.focus({ preventScroll: true });
    };
    // Esc puts the form away with what you typed in it, Cancel drops that
    form.onkeydown = e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); if (!f.starting) close(); } };
    cancel.onclick = () => { ctx.hold(); f.text = null; f.repo = ""; area.value = FIRST; close(); };
    area.oninput = () => { f.text = area.value === FIRST ? null : area.value; f.error = ""; set(err, ""); };
    repo.onchange = () => { f.repo = repo.value; f.error = ""; draw(); };
    const refuse = (why, field) => { f.error = why; draw(); field.focus(); };
    start.onclick = async () => {
      if (f.starting || locked()) return;
      const ws = repo.value, text = area.value;
      if (!ws) return refuse("Pick a repo first.", repo);
      if (!text.trim()) return refuse("Type a message first.", area);
      f.starting = true; f.error = "";
      moved(); draw();
      const r = await ctx.post("/api/discuss", { ws, text, ...about });
      if (r.ok) {
        ctx.prefs.set("discuss.repo." + customer, ws);
        Object.assign(f, { open: false, text: null, repo: "", started: true });
        await ctx.tick();                      // now the page knows the discussion
      }
      f.starting = false;
      moved();
      if (r.ok) { if (f.part.seen()) ctx.hold(); }          // the form goes and the button is another one
      else if (f.part.seen()) f.error = r.error || "Failed";
      else ctx.failed(customer, `The discussion of "${title}" was not started: ${r.error || "Failed"}`);
      f.part.ended(r.ok);
    };
    draw();
    f.part = {
      button, box,
      update(flag = false) { busy = flag; draw(); },
      seen: () => box.isConnected && !!button.offsetParent && shown(),
      ended(ok) {
        if (ok) area.value = FIRST;
        draw();
        // Start was off while it waited, so the focus fell to the page
        if (this.seen() && (document.activeElement === document.body || box.contains(document.activeElement))) (ok ? button : start).focus({ preventScroll: true });
      },
    };
    return f.part;
  }

  return {
    part,
    // what you typed for an item that is gone, to show it once more; "" for another item is what you look at now
    left(item) { gone = item ? keyOf({ item }) : ""; return written(forms.get(gone)); },
    forget(item) { forms.delete(keyOf({ item })); gone = ""; },
    // something typed that is not sent, for an item or a ticket that can still be discussed
    typed: () => [...forms].some(([key, f]) => written(f) && !talk(f.about) && (!f.about.item || key === gone || listed(f.about.item))),
  };
}

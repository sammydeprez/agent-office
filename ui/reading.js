// The reading pane: an agent's question or a person's item. It is built once per item and then only changed where
// something changed, so what you type, your cursor and the focus stay. Everything from outside goes in as text.

import { h, age, ago, dayClock, once, midnight, date, prefs } from "./dom.js";
import { SOURCES, ONLY_HERE } from "../followups.js";

const LINES = 12;          // of a terminal screen, until you ask for all of it
const PLAIN_KEYS = [["1", "1"], ["2", "2"], ["3", "3"], ["Enter", "enter"], ["Esc", "esc"]];
const safe = link => typeof link === "string" && link.startsWith("https://");
const set = (node, value) => { if (node.textContent !== value) node.textContent = value; };

export function createReading(ctx, on) {
  const { lists } = ctx;
  const el = h("div", { class: "read" });
  const answers = new Map();                 // question id -> what you typed
  const errors = new Map(), dates = new Map(), full = new Set();
  let pane = null;                           // { key, kind, update(row, d), row }

  // a changed draft is kept in this browser until the item is closed; it is never sent
  const draftKey = item => `draft.${item.customer}:${item.id}`;
  const changed = item => { try { return JSON.parse(prefs.get(draftKey(item), "null")).t; } catch (e) { return null; } };
  const keep = (item, text) => prefs.set(draftKey(item), text === item.draft ? "" : JSON.stringify({ t: text }));

  const back = () => h("button", { type: "button", class: "back", onclick: on.back }, "‹ Inbox");
  const button = (label, cls, onclick) => h("button", { type: "button", class: "b" + (cls ? " " + cls : ""), onclick }, label);
  async function copy(area, then) {
    try { await navigator.clipboard.writeText(area.value); on.say(then); }
    catch (e) { area.focus(); area.select(); on.say("Could not copy. The text is selected, so you can copy it yourself."); }
  }

  /* ---------- an agent's question ---------- */
  function question(row) {
    const id = row.q.id;
    const meta = h("p", { class: "meta" }), title = h("h2", {}), screen = h("pre", { class: "screen" }), more = h("button", { type: "button", class: "link" });
    const note = h("p", { class: "mid" }), pick = h("div", { class: "pick" }), err = h("p", { class: "err", role: "alert" });
    const area = h("textarea", { "aria-label": "Your reply to " + row.who });
    const label = h("label", {}, "Your reply. It is typed into this terminal and sent with Enter.", area);
    const sendBtn = button("Send answer", "main"), focus = button("Show in Herdr"), dismiss = button("Dismiss", "soft"), mute = button("", "soft");
    dismiss.title = "Closes this. Nothing is sent to the terminal.";
    mute.title = "No pushes for this session until you unmute it or it ends.";
    area.value = answers.get(id) || "";
    area.oninput = () => answers.set(id, area.value);
    area.onkeydown = e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.repeat) sendBtn.click(); };
    more.onclick = () => { if (!full.delete(id)) full.add(id); on.redraw(); };
    const node = h("article", {}, back(), h("div", {}, meta, title), h("div", { class: "term" }, screen, more), note, pick, label,
      h("div", { class: "do" }, sendBtn, focus, dismiss, mute, err));
    return { node, update(row, d) {
      const q = row.q, blocked = q.kind === "blocked";
      const ticket = (d.agents || []).flatMap(a => a.now).find(e => e.via === "terminal" && e.address === q.address && e.ticket !== q.address && e.ticket !== row.who);
      set(meta, [[row.who, row.customerName].filter(Boolean).join(", "), [ticket && ticket.ticket, "terminal " + q.address].filter(Boolean).join(", "),
                 `${q.ask ? "waiting" : "finished"} ${age(q.askedAt, d.now)}`].join(" · "));
      set(title, q.title);
      const lines = (q.screen || "").replace(/\s+$/, "").split("\n"), all = full.has(id);
      set(screen, (all ? lines : lines.slice(-LINES)).join("\n") || "(screen is empty)");
      more.hidden = lines.length <= LINES; set(more, all ? "Show less" : `Show all ${lines.length} lines`);
      note.hidden = !q.viewOnly;
      set(note, d.mode.herdr ? "Answer it in its own terminal: this session is not in a Herdr terminal on this computer."
        : "Answer it in its own terminal: without Herdr this page can show questions, not answer them.");
      // the prompt's own choices when the screen shows them, else plain keys; text into a prompt could choose something by accident
      const own = (q.options || []).length ? [...q.options.map(o => [`${o.key}. ${o.label}`, o.key]), ["Esc (cancel)", "esc"]] : null;
      const choices = q.viewOnly || !blocked ? [] : own || PLAIN_KEYS;
      pick.hidden = !choices.length; pick.classList.toggle("keys", !own);
      once(pick, [choices, row.who], () => [own || !choices.length ? null : h("span", { class: "mid" }, "Press:"),
        ...choices.map(([text, key]) => h("button", { type: "button", onclick: () => on.send(pane.row, "/api/answer", { id, keys: [key] },
          `"${text}" was not sent`, "Answer sent to " + pane.row.who) }, text))].filter(Boolean));
      label.hidden = sendBtn.hidden = blocked || q.viewOnly;
      sendBtn.onclick = () => on.send(row, "/api/answer", { id, text: area.value }, "The reply was not sent", "Answer sent to " + row.who);
      focus.hidden = !d.canFocus;
      focus.onclick = () => on.send(row, "/api/focus", { address: q.address }, "Show in Herdr did not work");
      dismiss.onclick = () => on.send(row, "/api/dismiss", { id }, "It was not closed", "Closed. Nothing was sent.");
      const target = d.targets.find(t => t.address === q.address);
      mute.hidden = !target; set(mute, target && target.muted ? "Unmute pushes" : "Mute pushes");
      mute.onclick = () => on.send(row, "/api/mute", { address: q.address, on: !(target && target.muted) }, "Mute was not saved");
    } };
  }

  /* ---------- a person's item ---------- */
  function item(row) {
    const meta = h("p", { class: "meta" }), title = h("h2", {}), said = h("div", { class: "said" }), status = h("p", { class: "mid" });
    const area = h("textarea", {}), label = h("label", {}, h("span", {}), area);
    const main = button("", "main"), done = button("Done"), tomorrow = button("Tomorrow", "soft"), when = button("Pick a date", "soft"), not = button("Not mine", "soft"), undo = button("Undo");
    const day = h("input", { type: "date", "aria-label": "Hide until" }), hide = h("button", { type: "submit", class: "b main" }, "Hide");
    const form = h("form", { class: "until", novalidate: "" }, h("span", { class: "mid" }, "Hide until"), day, hide);
    const err = h("p", { class: "err", role: "alert" }), here = h("p", { class: "sr", id: "only-here" }, ONLY_HERE);
    area.oninput = () => keep(pane.row.item, area.value);
    const openForm = open => { form.hidden = !open; when.setAttribute("aria-expanded", String(open)); };
    openForm(false);
    day.value = dates.get(row.key) || "";
    day.oninput = () => { dates.set(row.key, day.value); errors.delete(row.key); set(err, ""); };
    const later = (t, more) => on.act(pane.row, "snooze", { until: t.getTime() / 1000, ...more });
    tomorrow.onclick = () => later(midnight(new Date(), 1), { name: "Tomorrow", what: "Hidden until tomorrow", toast: "Back tomorrow" });
    when.onclick = () => {
      openForm(form.hidden);
      const t = midnight(new Date(), 1), two = n => String(n).padStart(2, "0");
      day.min = `${t.getFullYear()}-${two(t.getMonth() + 1)}-${two(t.getDate())}`;
      if (!form.hidden) day.focus();
    };
    form.onsubmit = e => {
      e.preventDefault();
      const [y, m, dd] = day.value.split("-").map(Number), t = new Date(y, m - 1, dd);
      if (!day.value || !(t >= midnight(new Date(), 1))) { errors.set(row.key, "Pick a date after today."); set(err, errors.get(row.key)); day.focus(); return; }
      later(t, { name: "Hide", what: `Hidden until ${date(t)}`, toast: `Hidden until ${date(t)}` });
    };
    form.onkeydown = e => { if (e.key === "Escape") { e.preventDefault(); openForm(false); when.focus(); } };
    done.onclick = () => on.act(pane.row, "done");
    not.onclick = () => on.act(pane.row, "not_mine");
    undo.onclick = () => on.act(pane.row, "reopen");
    const node = h("article", {}, back(), h("div", {}, meta, title), status, said, label,
      h("div", { class: "do" }, main, done, tomorrow, when, not, undo, err), form, here);     // a failure shows where the buttons are
    return { node, update(row, d) {
      const it = row.item, source = SOURCES[it.source] || it.source, open = row.kind === "item";
      set(meta, [[row.who === source ? "" : row.who, it.customerName].filter(Boolean).join(", "), source, it.at ? ago(it.since ?? it.at, d.now) : ""].filter(Boolean).join(" · "));
      set(title, it.summary);
      status.hidden = open; set(status, row.kind === "closed" ? "Closed for you." : row.what ? `Closed by you: ${row.what}.` : "");
      lists.messages(it).then(got => {
        once(said, [got, open], () => got.error ? [h("p", { class: "mid" }, "The messages could not be read: " + got.error)]
          : got.messages.map(m => h("p", {}, h("b", {}, `${m.mine ? "You" : m.author || source}, ${dayClock(m.at).replace(/^today /, "")}`), m.text)));
      });
      const mine = changed(it), text = mine ?? it.draft;
      label.hidden = !it.draft && mine == null;
      set(label.firstChild, open ? "Draft reply, change what you like" : "Your changed draft");
      if (area.value !== text && (mine != null || document.activeElement !== area)) area.value = text;
      const link = safe(it.link), draft = !label.hidden;
      main.hidden = !draft && !link;
      set(main, draft ? (link && open ? `Copy and open ${source}` : "Copy") : `Open in ${source}`);
      main.onclick = () => {
        if (draft) copy(area, link && open ? `Draft copied. Nothing was sent.` : "Copied. Nothing was sent.");
        if (link && (open || !draft)) window.open(it.link, "_blank", "noopener,noreferrer");
      };
      for (const b of [done, tomorrow, when, not]) b.hidden = !open;
      undo.hidden = open;
      if (!open) openForm(false);
      const jira = it.source === "jira";
      done.title = jira ? ONLY_HERE : "";
      if (jira) done.setAttribute("aria-describedby", here.id); else done.removeAttribute("aria-describedby");
      here.hidden = !jira;
    } };
  }

  /* ---------- gone while you read it ---------- */
  function notice(was) {
    const item = was && was.row.item, q = was && was.row.q;
    const text = item ? changed(item) : q ? answers.get(q.id) || null : null;
    const area = h("textarea", { "aria-label": "What you had written" });
    area.value = text || "";
    return h("article", {}, back(), h("div", {}, h("p", { class: "meta" }, "No longer on the list"), h("h2", {}, was ? was.row.text : "This item is gone")),
      h("p", {}, q ? "It was closed or answered elsewhere: in its terminal, or in another window."
        : "It was closed or changed elsewhere: by a check, or in another window or on another device."),
      text ? h("label", {}, q ? "What you had typed" : "Your changed draft", area) : null,
      h("div", { class: "do" }, text ? button("Copy", "main", () => copy(area, "Copied. Nothing was sent.")) : null, button("Close", "", on.dismissed)));
  }

  return {
    el,
    show(row, d) {
      const kind = row.q ? "q" : "i";
      if (!pane || pane.key !== row.key || pane.kind !== kind) {
        pane = { key: row.key, kind, ...(row.q ? question(row) : item(row)) };
        el.replaceChildren(pane.node); el.scrollTop = 0;
      }
      pane.row = row;
      pane.update(row, d);
      this.busy(on.pending(row.key));
      set(pane.node.querySelector(".err"), errors.get(row.key) || "");
    },
    gone(key) {
      if (pane && pane.key === key && pane.kind === "gone") return;
      const was = pane && pane.key === key ? pane : null;
      pane = { key, kind: "gone" };
      el.replaceChildren(notice(was));
    },
    // while a click is on its way nothing can be pressed twice
    busy(flag) { for (const b of el.querySelectorAll(".do button, .pick button, .until button")) b.disabled = flag; },
    failed(key, text) { if (text) errors.set(key, text); else errors.delete(key); },
    clear() {
      if (pane && pane.kind === "none") return;
      pane = { key: "", kind: "none" };
      el.replaceChildren(h("div", { class: "none" }, h("b", {}, "Nothing selected"), "Choose an item on the left."));
    },
    focus() { const b = el.querySelector(".back"); if (b) b.focus({ preventScroll: true }); },
    forgetDraft: item => prefs.set(draftKey(item), ""),
    forgetAnswer: id => answers.delete(id),
  };
}

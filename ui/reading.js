// The reading pane: an agent's question or a person's item. It is built once per item and then only changed where
// something changed, so what you type, your cursor and the focus stay. Everything from outside goes in as text.

import { h, age, ago, dayClock, once, midnight, date } from "./dom.js";
import { SOURCES, onlyHere } from "../followups.js";

const LINES = 12;          // of a terminal screen, until you ask for all of it
const AIR = 8;             // below the buttons, so that they do not stand on the edge
const LEAST = 96;          // of a screen that gives way to the reply field: less than this cannot be read
// what the terminal drew over or between what the agent said; a recap only when both of its ends are there
const clean = screen => screen.replace(/\n?[ \t]*※ recap:(?:(?!\n[ \t]*\n)[\s\S]){0,600}?\(disable recaps in \/config\)/g, "")
  .replace(/[ \t]*Jump to bottom \([^()\n]*\) ↓[ \t]*/g, " ");
const TRUST = "Claude asks once whether you trust this folder, before it does anything in it. Answer that in Herdr on your Mac: this page does not answer it for you.";
const PLAIN_KEYS = [["1", "1"], ["2", "2"], ["3", "3"], ["Enter", "enter"], ["Esc", "esc"]];
const safe = link => typeof link === "string" && link.startsWith("https://");
const set = (node, value) => { if (node.textContent !== value) node.textContent = value; };

// where a stopped prompt starts, as asked() in server.py finds it: a rule or the top of a box at the left edge, and
// for Codex, which draws none, its question
const EDGE = /^(?:[─━]{10}|[╭┌][─━])/, CHOICE = /^\s*(?:[❯›>]\s*)?(\d)[.)]\s+(\S.*?)\s*$/, KEY_HINT = /^ {0,2}(?=\S).*\b(esc|enter|tab) to /i;
const CODEX_ASKS = /^\s*(Would you like to (run the following command|make the following edits|grant these permissions|send input to .+)|Do you want to approve network access to .+)\?$/;
// of the parts that the screen text of a prompt is written in: all, from a few lines above it up to its choices, and it alone
const ALL = [0, 3], LEAD = [1, 2], PROMPT = [2, 2];
/* start: the first line of the prompt, -1 when that cannot be told. end: where its choices and key hint start, when the
   buttons carry each of them in full; else the end of the screen. buttons: the choices of the screen, null for plain keys. */
function promptIn(lines, buttons) {
  let start, end = lines.length;
  if (buttons) {
    let first = end - 1;
    while (first >= 0 && CHOICE.exec(lines[first])?.[1] !== "1") first--;
    if (first < 0) return { start: -1, end };
    const menu = lines.slice(first), above = lines.slice(0, first);
    start = menu.some(l => /^\s*›/.test(l)) ? above.findIndex(l => CODEX_ASKS.test(l)) : above.findLastIndex(l => EDGE.test(l));
    // a choice that is wrapped, explained or cut short on its button stays in the text
    if (menu.every(l => { const m = CHOICE.exec(l); return m ? buttons.some(b => b.key === m[1] && b.label === m[2]) : !l.trim() || EDGE.test(l) || KEY_HINT.test(l); }))
      end = first;
  } else {
    start = lines.findIndex(l => CODEX_ASKS.test(l));
    if (start < 0) start = lines.findIndex(l => EDGE.test(l));      // the topmost: more is shown rather than less
  }
  if (/^[─━]+$/.test(lines[start])) start++;
  while (end > Math.max(start, 0) && !lines[end - 1].trim()) end--;
  return { start: start < end ? start : -1, end };
}

// what was typed when the page loaded itself again
const KEPT = "office.answers";
function kept() {
  try {
    const found = JSON.parse(sessionStorage.getItem(KEPT));
    sessionStorage.removeItem(KEPT);
    return Array.isArray(found) ? found : [];
  } catch (e) { return []; }
}

export function createReading(ctx, on) {
  const { lists } = ctx;
  const el = h("div", { class: "read" });
  const answers = new Map(kept());            // question id -> what you typed
  const errors = new Map(), dates = new Map(), full = new Set();
  let pane = null;                           // { key, kind, update(row, d), row }
  const { changed, keep } = on.drafts;
  // what slid in by itself does not send or save yet; "free" buttons do neither
  el.addEventListener("click", e => {
    if (on.locked() && e.target.closest(".do button:not(.free), .pick button, .until button")) { e.preventDefault(); e.stopPropagation(); }
  }, true);

  // With a finger the buttons stick to the foot of the pane; the line that explains them stays in the text, after them.
  const touch = matchMedia("(pointer: coarse)").matches;
  const back = () => h("button", { type: "button", class: "back", onclick: on.back }, "‹ Inbox");
  const narrow = matchMedia("(max-width: 820px)");
  // to the reply field or the choices, for when they cannot be in sight
  function reply(area, pick) {
    return h("button", { type: "button", class: "link reply", hidden: "", onclick: () => {
      const to = area.offsetParent ? area : pick;        // not a choice: a second Enter would press it
      to.focus({ preventScroll: true });
      (to === area ? area.closest("label") : pick).scrollIntoView({ block: "start" });
    } }, "Reply");
  }
  /* The screen text gives way until what you answer with shows, and no button that sticks lies over it: the reply
     field, or the choices of a stopped prompt. Where that is not enough a button at the top goes there. Of a stopped
     prompt only what stands around it gives way: you never get the choices without all that they are about. */
  function fit() {
    const p = pane;
    if (!p || !p.jump) return;
    // while you type, the keyboard can take height away: then nothing moves
    if (document.activeElement === p.area && p.width === el.clientWidth) return;
    p.width = el.clientWidth;
    const { jump, node, screen, pick, views } = p;
    const had = document.activeElement === jump;      // it is hidden while the room is measured, which takes the focus
    const whole = () => {
      if (views) p.show(views[0]);
      else if (screen) { screen.style.maxHeight = ""; screen.classList.remove("cut"); p.more.hidden = p.short; }
    };
    jump.hidden = true; node.classList.remove("loose"); whole();
    const target = p.area.offsetParent ? p.area : pick && pick.offsetParent ? pick : null;
    if (!target || !el.clientHeight) return;
    node.classList.add("loose");                 // buttons that stick would be measured where they stick
    const bar = node.querySelector(".do");
    const past = ends => Math.max(...ends.map(n => n.getBoundingClientRect().bottom)) + AIR - el.getBoundingClientRect().top + el.scrollTop - el.clientHeight;
    const shows = ends => {
      const over = () => past(ends);
      if (over() <= 0) return true;
      if (!screen || p.all) return false;
      if (views) {                               // a prompt is never cut through: parts are left out whole
        if (views.slice(1).some(view => { p.show(view); return over() <= 0; })) return true;
        whole(); return false;
      }
      p.more.hidden = false;                     // "Show all" comes with a shorter text and takes room too
      for (let again = 0; again < 2 && over() > 0; again++) {
        const room = Math.floor(screen.getBoundingClientRect().height - over());
        if (room < LEAST) break;
        screen.style.maxHeight = room + "px"; screen.classList.add("cut");
      }
      if (over() > 0.5) { whole(); return false; }
      screen.scrollTop = screen.scrollHeight || 0;          // the end of it
      return true;
    };
    if (shows([target, bar, ...bar.querySelectorAll("button")].filter(n => n.offsetParent))) return node.classList.remove("loose");
    if (target === pick && shows([pick])) return;          // the choices show, the other buttons stay in the text
    if (target === pick && views) {                        // a prompt: all that it is about with the first choice at the least
      p.show(views[views.length - 1]);
      if (past([pick.querySelector("button")]) <= 0) return;
      p.show(ALL);                                         // nothing is left out: you pass all of it on the way down
    }
    const place = narrow.matches ? p.top : p.titled;
    if (jump.parentNode !== place) place.append(jump);
    set(jump, target === pick ? "Answer" : "Reply");
    jump.hidden = false;
    if (had) jump.focus({ preventScroll: true });
  }
  const button = (label, cls, onclick) => h("button", { type: "button", class: "b" + (cls ? " " + cls : ""), onclick }, label);
  const NOT_COPIED = "Not copied. Select the text and copy it yourself.";
  // failed() shows that it did not work where it stays: the other tab may be in front by now
  async function copy(area, then, failed = () => on.say(NOT_COPIED)) {
    try { await navigator.clipboard.writeText(area.value); on.say(then); return true; }
    catch (e) { area.focus(); area.select(); failed(); return false; }
  }

  /* ---------- an agent's question ---------- */
  function question(row) {
    const id = row.q.id;
    const meta = h("p", { class: "meta" }), title = h("h2", { tabindex: "-1" }), screen = h("pre", { class: "screen" }, h("span", {}), h("span", {}), h("span", {}), h("span", {})), more = h("button", { type: "button", class: "link" });
    const note = h("p", { class: "mid" }), pick = h("div", { class: "pick", tabindex: "-1", role: "group", "aria-label": "Choices" }), err = h("p", { class: "err", role: "alert" });
    const area = h("textarea", { "aria-label": "Your reply to " + row.who });
    const words = h("span", {}), label = h("label", {}, words, area);
    const link = h("button", { type: "button", class: "link", onclick: () => ctx.open(pane.row.about.item ? "inbox" : "work", pane.row.about) });
    const about = h("p", { class: "about" }, "About: ", link);
    const sendBtn = button("Send answer", "main"), focus = button("Show in Herdr", "free"), dismiss = button("Dismiss", "soft"), mute = button("", "soft");
    const keeps = h("p", { class: "mid why", id: "dismiss-does" }), wait = h("p", { class: "mid wait", role: "status" });
    dismiss.setAttribute("aria-describedby", keeps.id);
    mute.title = "No pushes for this session until you unmute it or it ends.";
    area.value = answers.get(id) || "";
    area.oninput = () => { answers.set(id, area.value); errors.delete(row.key); set(err, ""); };
    area.onkeydown = e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.repeat) sendBtn.click(); };
    more.onclick = () => { if (!full.delete(id)) full.add(id); pane.width = null; on.redraw(); };
    const jump = reply(area, pick), top = h("div", { class: "top" }, back()), titled = h("div", { class: "titled" }, title);
    const node = h("article", {}, top, h("div", {}, meta, titled, about), h("div", { class: "term" }, screen, more), note, pick, label,
      h("div", { class: "do" }, sendBtn, focus, dismiss, mute, touch ? null : keeps, wait, err), touch ? keeps : null);
    let mark;                                  // of the prompt that the choices are for
    // some of the four parts of the screen text show. None is written again for that, so a selection in it stays.
    function show([from, to]) {
      const parts = [...screen.children];
      parts.forEach((part, n) => { part.hidden = n < from || n > to; });
      screen.classList.toggle("partial", parts.slice(0, from).some(part => /[^─━\s]/.test(part.textContent)));      // something stood above
      more.hidden = !this.all && !parts.some(part => part.hidden && part.textContent.trim());
    }
    return { node, area, jump, top, titled, screen, more, pick, show, update(row, d) {
      const q = row.q, blocked = q.kind === "blocked", talk = (d.discussions || []).some(t => t.address === q.address);
      if (mark !== undefined && mark !== q.mark) on.changed(row.key);
      mark = q.mark;
      const ticket = (d.agents || []).flatMap(a => a.now).find(e => e.via === "terminal" && e.address === q.address && ![q.address, q.name, row.who].includes(e.ticket));
      set(meta, [[row.who, row.customerName].filter(Boolean).join(", "), [ticket && ticket.ticket, "terminal " + q.address].filter(Boolean).join(", "),
                 `${!q.ask ? "finished" : blocked ? "waiting" : "waits for your reply ·"} ${age(q.askedAt, d.now)}`].join(" · "));
      set(title, q.title);
      about.hidden = !row.about; set(link, row.about ? row.about.text : "");
      set(words, talk ? "Your reply" : "Your reply. It is typed into this terminal and sent with Enter.");
      note.hidden = !q.viewOnly && !q.trust;
      set(note, q.trust ? TRUST : d.mode.herdr ? "Answer it in its own terminal: this session is not in a Herdr terminal on this computer."
        : "Answer it in its own terminal: without Herdr this page can show questions, not answer them.");
      // the prompt's own choices when the screen shows them, else plain keys; text into a prompt could choose something by accident
      const own = (q.options || []).length ? [...q.options.map(o => [`${o.key}. ${o.label}`, o.key]), ["Esc (cancel)", "esc"]] : null;
      const choices = q.viewOnly || q.trust || !blocked ? [] : own || PLAIN_KEYS;
      // the answer in a discussion is what you came for, so all of it shows until you fold it
      const lines = clean(q.screen || "").replace(/\s+$/, "").split("\n"), all = full.has(id) !== (talk && !blocked);
      const prompt = choices.length && lines.join("") ? promptIn(lines, own && q.options) : null;
      let texts = ["", "", (all ? lines : lines.slice(-LINES)).join("\n") || "(screen is empty)", ""];
      if (prompt) {                // all of it, in four parts: above, a few lines before the prompt, the prompt, its choices
        const { start, end } = prompt, known = start >= 0;
        const cuts = known ? [0, Math.max(0, Math.min(start, end - LINES)), start, end, lines.length] : [0, 0, 0, lines.length, lines.length];
        texts = texts.map((_, n) => lines.slice(cuts[n], cuts[n + 1]).join("\n") + (cuts[n] < cuts[n + 1] && cuts[n + 1] < lines.length ? "\n" : ""));
        this.views = all || !known ? [ALL] : lines.length > LINES ? [LEAD, PROMPT] : [ALL, LEAD, PROMPT];
      } else this.views = null;
      texts.forEach((text, n) => set(screen.children[n], text));
      this.all = all; this.short = lines.length <= LINES && !full.has(id);
      if (prompt) this.show(this.views[0]);
      else { this.show(ALL); more.hidden = this.short && !screen.classList.contains("cut"); }
      set(more, all ? "Show less" : `Show all ${lines.length} lines`);
      pick.hidden = !choices.length; pick.classList.toggle("keys", !own);
      // another prompt has new buttons, so a press that began on the old ones is void
      once(pick, [choices, row.who, q.mark], () => [own || !choices.length ? null : h("span", { class: "mid" }, "Press:"),
        ...choices.map(([text, key]) => h("button", { type: "button", onclick: () => on.send(pane.row, "/api/answer", { id, keys: [key], mark: q.mark },
          `"${text}" was not sent`, "Answer sent to " + pane.row.who) }, text))].filter(Boolean));
      label.hidden = sendBtn.hidden = blocked || q.viewOnly;
      set(keeps, q.ask ? "Dismiss takes it off the list. The agent keeps waiting." : "Dismiss takes it off the list.");
      sendBtn.onclick = () => {
        if (!area.value.trim()) { errors.set(row.key, "Type a reply first."); set(err, errors.get(row.key)); area.focus(); return; }
        on.send(row, "/api/answer", { id, text: area.value }, "The reply was not sent", "Answer sent to " + row.who);
      };
      focus.hidden = !d.canFocus;
      focus.onclick = () => on.send(row, "/api/focus", { address: q.address }, "Show in Herdr did not work");
      dismiss.onclick = () => on.dismiss(row);
      const target = d.targets.find(t => t.address === q.address);
      mute.hidden = !target; set(mute, target && target.muted ? "Unmute pushes" : "Mute pushes");
      mute.onclick = () => on.send(row, "/api/mute", { address: q.address, on: !(target && target.muted) }, "Mute was not saved");
    } };
  }

  /* ---------- a person's item ---------- */
  function item(row) {
    const meta = h("p", { class: "meta" }), title = h("h2", { tabindex: "-1" }), said = h("div", { class: "said" }), status = h("p", { class: "mid" });
    const area = h("textarea", {}), label = h("label", {}, h("span", {}), area);
    const main = button("", "main free"), done = button("Done"), tomorrow = button("Tomorrow", "soft"), when = button("Pick a date", "soft free"), not = button("Not mine", "soft"), undo = button("Undo");
    const day = h("input", { type: "date", "aria-label": "Hide until" }), hide = h("button", { type: "submit", class: "b main" }, "Hide");
    const form = h("form", { class: "until", novalidate: "" }, h("span", { class: "mid" }, "Hide until"), day, hide);
    const err = h("p", { class: "err", role: "alert" }), here = h("p", { class: "mid why", id: "only-here" });
    const wait = h("p", { class: "mid wait", role: "status" });
    area.oninput = () => keep(pane.row.item, area.value);
    const openForm = open => { form.hidden = !open; when.setAttribute("aria-expanded", String(open)); };
    openForm(false);
    const { customer, id } = row.item;
    const talk = ctx.discuss.part({ about: { item: { customer, id } }, customer, title: row.item.summary, locked: on.locked, shown: () => on.seen(row.key),
      repos: () => ctx.state().workspaces.filter(ws => ws.customer === customer).map(ws => [ws.path, ws.repo]) });
    day.value = dates.get(row.key) || "";
    day.oninput = () => { dates.set(row.key, day.value); errors.delete(row.key); set(err, ""); };
    const later = (t, more) => on.act(pane.row, "snooze", { until: t.getTime() / 1000, ...more });
    tomorrow.onclick = () => later(midnight(new Date(), 1), { name: "Tomorrow", toast: "Back tomorrow" });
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
      later(t, { name: "Hide", toast: `Hidden until ${date(t)}` });
    };
    form.onkeydown = e => { if (e.key === "Escape") { e.preventDefault(); openForm(false); when.focus(); } };
    done.onclick = () => on.act(pane.row, "done");
    not.onclick = () => on.act(pane.row, "not_mine");
    undo.onclick = () => on.act(pane.row, "reopen");
    const jump = reply(area), top = h("div", { class: "top" }, back()), titled = h("div", { class: "titled" }, title);
    const node = h("article", {}, top, h("div", {}, meta, titled), status, said, label,
      h("div", { class: "do" }, main, done, tomorrow, when, not, talk.button, undo, touch ? null : here, wait, err),     // a failure shows where the buttons are
      touch ? here : null, form, talk.box);
    return { node, area, jump, top, titled, busy(flag) {
      talk.update(flag);
      if (pane.row.kind !== "item") talk.button.hidden = talk.box.hidden = true;
    }, update(row, d) {
      const it = row.item, source = SOURCES[it.source] || it.source, open = row.kind === "item";
      set(meta, [[row.who === source ? "" : row.who, it.customerName].filter(Boolean).join(", "), source, it.at ? ago(it.since ?? it.at, d.now) : ""].filter(Boolean).join(" · "));
      set(title, it.summary);
      status.hidden = open; set(status, row.kind === "closed" ? "Closed for you." : row.what ? `Closed by you: ${row.what}.` : "");
      lists.messages(it).then(got => {
        once(said, [got, open], () => got.error ? [h("p", { class: "mid" }, "The messages could not be read: " + got.error)]
          : got.messages.map(m => h("p", {}, h("b", {}, `${m.mine ? "You" : m.author || source}, ${dayClock(m.at).replace(/^today /, "")}`), m.text)));
        if (pane.node === node) fit();          // the messages push the draft down
      });
      const mine = changed(it), text = mine ?? it.draft;
      label.hidden = !it.draft && mine == null;
      set(label.firstChild, open ? "Draft reply, change what you like" : mine != null ? "Your changed draft" : "Draft");
      if (area.value !== text && (mine != null || document.activeElement !== area)) area.value = text;
      const link = safe(it.link), draft = !label.hidden;
      main.hidden = !draft && !link;
      set(main, draft ? (link && open ? `Copy and open ${source}` : "Copy") : `Open in ${source}`);
      main.onclick = () => {
        if (draft) copy(area, link && open ? `Draft copied. Nothing was sent.` : "Copied. Nothing was sent.",
          () => { errors.set(row.key, NOT_COPIED); set(err, NOT_COPIED); })
          .then(ok => { if (ok && errors.get(row.key) === NOT_COPIED) { errors.delete(row.key); set(err, ""); } });
        if (link && (open || !draft)) window.open(it.link, "_blank", "noopener,noreferrer");
      };
      for (const b of [done, tomorrow, when, not]) b.hidden = !open;
      undo.hidden = open;
      if (!open) openForm(false);
      const only = onlyHere(it.source);
      done.title = here.textContent = only;
      if (only) done.setAttribute("aria-describedby", here.id); else done.removeAttribute("aria-describedby");
      here.hidden = !only;
    } };
  }

  /* ---------- gone while you read it ---------- */
  function notice(was) {
    const item = was && was.row.item, q = was && was.row.q;
    const talked = ctx.discuss.left(item);
    const text = item ? changed(item) : q ? answers.get(q.id) || null : null;
    const area = h("textarea", { "aria-label": "What you had written" });
    area.value = text || "";
    return h("article", {}, back(), h("div", {}, h("p", { class: "meta" }, "No longer on the list"), h("h2", {}, was ? was.row.text : "This item is gone")),
      h("p", {}, q ? "It was closed or answered elsewhere: in its terminal, or in another window."
        : "It was closed or changed elsewhere: by a check, or in another window or on another device."),
      text ? h("label", {}, q ? "What you had typed" : "Your changed draft", area) : null,
      talked ? h("label", {}, "What you had typed to discuss it", h("textarea", {}, talked)) : null,
      h("div", { class: "do" }, text ? button("Copy", "main free", () => copy(area, "Copied. Nothing was sent.")) : null,
        button("Close", "free", () => { if (item) ctx.discuss.forget(item); on.dismissed(); })));
  }

  return {
    el,
    show(row, d) {
      const kind = row.q ? "q" : "i";
      if (!pane || pane.key !== row.key || pane.kind !== kind) {
        ctx.discuss.left(null);
        pane = { key: row.key, kind, ...(row.q ? question(row) : item(row)) };
        el.replaceChildren(pane.node); el.scrollTop = 0;
      }
      pane.row = row;
      pane.update(row, d);
      this.busy(on.pending(row.key));
      set(pane.node.querySelector(".err"), errors.get(row.key) || "");
      fit();
    },
    fit,
    gone(key) {
      if (pane && pane.key === key && pane.kind === "gone") return;
      const was = pane && pane.key === key ? pane : null;
      pane = { key, kind: "gone" };
      el.replaceChildren(notice(was));
    },
    // while a click is on its way nothing can be pressed twice
    busy(flag) {
      for (const b of el.querySelectorAll(".do button, .pick button, .until button")) b.disabled = flag;
      const wait = el.querySelector(".wait"), err = el.querySelector(".err");
      if (wait) set(wait, flag ? (pane.kind === "q" ? "Sending…" : "Saving…") : "");
      if (flag && err) set(err, "");
      pane.busy?.(flag);
    },
    shows: key => !!pane && pane.key === key,
    focusTitle() { const t = el.querySelector("h2"); if (t) t.focus({ preventScroll: true }); },
    failed(key, text) { if (text) errors.set(key, text); else errors.delete(key); },
    clear() {
      if (pane && pane.kind === "none") return;
      ctx.discuss.left(null);
      pane = { key: "", kind: "none" };
      el.replaceChildren(h("div", { class: "none" }, h("b", {}, "Nothing selected"), "Choose an item on the left."));
    },
    focus() { const b = el.querySelector(".back"); if (b) b.focus({ preventScroll: true }); },
    forgetAnswer: id => answers.delete(id),
    typed: counts => [...answers].some(([id, text]) => text.trim() && counts(id)),
    // for the page that comes after a reload; false when this browser does not keep it
    keepAnswers() {
      const typed = [...answers].filter(([, text]) => text.trim());
      try { sessionStorage.setItem(KEPT, JSON.stringify(typed)); return true; } catch (e) { return !typed.length; }
    },
  };
}

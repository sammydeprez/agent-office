// Settings: one card per customer with how its follow-ups are set up. Three values can be changed here, the rest is
// only shown. Names, paths and errors come from files and other systems: they go in as text only.

import { h, once, place, day, clock, dayClock } from "./dom.js";
import { SOURCES } from "../followups.js";

const LEVELS = [["read", "No drafts, list only"], ["draft", "Drafts"]];
const money = n => "$" + (Number(n.toFixed(2)) === n ? n.toFixed(2) : n);
// what can be changed: how it reads, the control to change it with, and what goes to the server
const FIELDS = [
  { key: "level", label: "Replies", show: v => (LEVELS.find(l => l[0] === v) || [v, v])[1],
    control: () => h("select", {}, ...LEVELS.map(([value, text]) => h("option", { value }, text))), read: v => v },
  { key: "run_at", label: "Daily check", show: v => `${v} on weekdays`, control: () => h("input", { type: "time" }), read: v => v,
    hint: "A day that had its check gets no second one." },
  { key: "budget_usd", label: "Budget", show: v => `${money(v)} per check`, control: () => h("input", { type: "number", min: "0.01", max: "10", step: "0.01" }),
    read: v => (v.trim() ? Number(v) : ""), hint: "From $0.01 to $10." },
];
const there = name => `The key is there now. Refresh in the Inbox to read ${name}.`;
const lower = text => text.charAt(0).toLowerCase() + text.slice(1);
// below the work root a path goes without it, elsewhere its last two parts will do
const short = (path, root) => (root && path.startsWith(root + "/") ? path.slice(root.length + 1) : path.split("/").filter(Boolean).slice(-2).join("/"));

export function createCustomers(ctx) {
  const { lists } = ctx;
  let d = null;
  // a node of a card that is not on the page has no parent to be hidden by
  const visible = node => node.isConnected && !!node.offsetParent;

  const cards = new Map(), broken = new Map(), all = h("div", {});
  const saved = h("p", { class: "sr", role: "status" });      // says what was saved to a screen reader
  const heading = h("h2", { tabindex: "-1" }, "Customers");
  const el = h("section", {}, heading,
    h("p", { class: "mid" }, "How the follow-ups of each customer are set up. The rest is changed in its customer.json."), all, saved);

  const fact = (label, ...value) => h("div", { class: "fact" }, h("dt", {}, label), h("dd", {}, ...value));

  /* ---------- a value that can be changed in place ---------- */
  function editable(card, f) {
    const id = `card-${card.id}-${f.key}`;
    const value = h("span", { id }), why = h("p", { class: "err", role: "alert" });
    const change = h("button", { type: "button", class: "link", "aria-describedby": id }, "Change"), view = h("div", { class: "val" }, value, change);
    const row = fact(f.label, view, why), one = { el: row, value, change, edit: null };
    function close(focus) {
      one.edit.box.remove();
      one.edit = null; view.hidden = false; why.textContent = "";
      if (focus) change.focus();
    }
    async function save() {
      const edit = one.edit;
      if (!edit || edit.busy) return;
      const busy = on => { edit.busy = on; edit.ok.disabled = edit.no.disabled = edit.control.disabled = on; };
      const sent = f.read(edit.control.value);
      busy(true); why.textContent = saved.textContent = "";
      const r = await ctx.post("/api/followups/setting", { customer: card.id, [f.key]: sent });
      busy(false);
      // a button that goes off drops the focus: it comes back only when it is not somewhere else by now
      const here = visible(edit.box) && (document.activeElement === document.body || edit.box.contains(document.activeElement));
      if (r.ok) {
        card.got[f.key] = sent;
        saved.textContent = `Saved: ${f.label} of ${card.got.name}, ${f.show(sent)}`;
        close(here);
        draw(card);
        return load(card);
      }
      why.textContent = "Not saved: " + r.error;
      if (here) edit.control.focus();
      if (!visible(why)) ctx.failed(card.id, `${f.label} was not saved: ${r.error}`);
    }
    change.onclick = () => {
      why.textContent = "";
      const control = f.control();
      control.value = String(card.got[f.key]);
      control.setAttribute("aria-label", `${f.label} of ${card.got.name}`);
      const of = `${f.label} of ${card.got.name}`;
      const ok = h("button", { type: "button", class: "b main", "aria-label": `Save ${of}`, onclick: save }, "Save");
      const no = h("button", { type: "button", class: "b soft", "aria-label": `Cancel ${of}`, onclick: () => close(true) }, "Cancel");
      const hint = f.hint && h("p", { class: "mid", id: id + "-hint" }, f.hint);
      if (hint) control.setAttribute("aria-describedby", id + "-hint");
      const box = h("div", { class: "edit" }, control, ok, no, hint);
      box.onkeydown = e => {
        if (e.key === "Escape") { e.preventDefault(); if (!one.edit.busy) close(true); }
        else if (e.key === "Enter" && e.target === control) { e.preventDefault(); save(); }
      };
      one.edit = { box, control, ok, no, was: control.value, busy: false };
      view.hidden = true;
      row.lastChild.insertBefore(box, why);
      control.focus();
    };
    return one;
  }

  /* ---------- the Slack channels, behind "Show" ---------- */
  function channelRow(card, channel) {
    const name = h("span", {}), box = h("input", { type: "checkbox", role: "switch" }), why = h("p", { class: "err", role: "alert" });
    const row = { el: h("div", {}, h("label", { class: "set" }, name, box), why), name, box };
    box.onchange = async () => {
      const on = box.checked, visit = ctx.visits();
      box.disabled = true; why.textContent = "";
      const r = await lists.setChannel(card.id, channel, on);
      box.disabled = false;
      if (r.ok) return;
      box.checked = !on; why.textContent = "Not saved: " + r.error;
      // after a switch of customer the lists tell it themselves
      if (visit === ctx.visits() && !visible(why)) ctx.failed(card.id, `The switch of the channel ${name.textContent} was not saved: ${r.error}`);
    };
    return row;
  }
  function channels(card) {
    const toggle = h("button", { type: "button", class: "link", "aria-expanded": "false" }, "Show");
    const search = h("input", { type: "search", placeholder: "Search channels", "aria-label": "Search channels", oninput: () => draw(card) });
    const note = h("p", { class: "mid" }), list = h("div", {});
    const panel = h("dd", { class: "channels", hidden: "" },
      h("p", { class: "mid" }, "A channel that is switched off is not read from the next check on. What is already on the list stays."),
      search, note, list);
    toggle.onclick = () => {
      panel.hidden = !panel.hidden;
      toggle.textContent = panel.hidden ? "Show" : "Hide";
      toggle.setAttribute("aria-expanded", String(!panel.hidden));
      draw(card);
    };
    return { toggle, panel, search, note, list, rows: new Map() };
  }
  function drawChannels(card, slack) {
    const l = lists.list(card.id), data = l && l.data, words = slack.search.value.trim().toLowerCase();
    const known = data ? [...data.channels].sort((a, z) => a.name.localeCompare(z.name)) : [];
    const found = known.filter(x => x.name.toLowerCase().includes(words));
    slack.toggle.setAttribute("aria-label", `${slack.toggle.textContent} the Slack channels of ${card.got.name}`);
    slack.note.textContent = !data ? (l && l.failed ? "The channels could not be read: " + l.failed : "Loading…")
      : !known.length ? "No channels known yet. They appear after a check that reads Slack." : !found.length ? "No channel has that name." : "";
    slack.note.hidden = !slack.note.textContent;
    slack.search.hidden = known.length < 2 && !words;
    place(slack.list, found.map(x => {
      if (!slack.rows.has(x.id)) slack.rows.set(x.id, channelRow(card, x.id));
      const row = slack.rows.get(x.id);
      row.name.textContent = x.name;
      if (!row.box.disabled) row.box.checked = x.on;
      return row.el;
    }));
  }

  /* ---------- the sources ---------- */
  const failed = s => `failed${s.failedSince ? ` since ${dayClock(s.failedSince)}` : ""}: ${s.error}`;
  // [[how it reads, its colour]] of one source, from what the last check said and what the Keychain has
  function standing(s, live, sources) {
    // a board that cannot be read is no alarm in the Inbox: this card is where it is told, with what to do
    const unread = s.name === "boards" ? live.boardProblems : [];
    const boards = !unread.length ? [] : [[`${unread.length} ${unread.length === 1 ? "board was" : "boards were"} not read.`, "err"],
      ...unread.map(b => [`${b.path}: ${b.error.replace(/\.$/, "")}.`, "mid"]),
      ["Where it differs from Jira is not in the list. Correct the file, then press Refresh in the Inbox.", "mid"]];
    const jira = sources.find(x => x.name === "jira");
    if (s.name === "boards" && !s.error) {      // what is wrong with the boards themselves is said either way
      if (!jira) return [["Not compared: that needs Jira.", "mid"], ...boards];
      if (jira.error && !jira.incomplete) return [["Not compared: Jira failed.", "mid"], ...boards];
      if (jira.okAt == null) return [["Not compared: Jira was not read yet.", "mid"], ...boards];
    }
    // an error about the key is old news once the key is there: only a check can clear it
    if (s.key === "there" && /Keychain/.test(s.error) && !/server\.py sign-in|cannot save/.test(s.error)) return [[there(SOURCES[s.name] || s.name), "mid"]];
    let run = s.error ? [s.incomplete ? `not read completely: ${s.error}` : failed(s), "err"] : s.okAt == null ? ["never read yet", "mid"] : ["working", "good"];
    if (unread.length) return s.error ? [run, ...boards] : boards;
    if (s.name === "slack" && !s.error && s.okAt != null && live.channels) {
      const off = live.channels.filter(c => !c.on).length;
      const n = live.channels.length;
      run = [`working, ${off ? `${n - off} of ${n}` : n} ${n === 1 ? "channel" : "channels"}${off ? " read" : ""}`, "good"];
    }
    if (s.key === "missing") return [[s.name === "devcenter" ? `Not signed in: ${s.keyName} is not in the Keychain` : `The key is missing in the Keychain: ${s.keyName}`, "err"], [s.name === "devcenter" ? "Sign in as in the README under Dev Center." : "Add it as in the README under Setup.", "mid"],
      ...(run[1] === "good" || s.error ? [[`Last check: ${run[0]}`, "mid"]] : [])];
    if (/^cannot save /.test(s.error)) return [run, ["Unlock the login keychain on the Mac of the office, then press Refresh in the Inbox.", "mid"]];
    if (s.key === "unknown") return [run, [`The Keychain could not be checked for ${s.keyName}.`, "mid"]];
    return [run];
  }
  function sourceRow(card, name) {
    const status = h("div", { class: "status" }), slack = name === "slack" ? channels(card) : null;
    const label = SOURCES[name] || name;
    const check = h("button", { type: "button", class: "link", hidden: "", "aria-label": `Check again for the ${label} key`,
      onclick: async () => {
        saved.textContent = "";
        await load(card, check);
        const key = !card.failed && card.got.sources.find(s => s.name === name)?.key;
        row.still = key === "missing" ? `Still missing, checked ${clock(Date.now() / 1000)}.` : "";
        saved.textContent = row.still || (key === "there" ? there(label) : "");
        draw(card);
      } }, "Check again");
    const el = fact(label, h("div", { class: "val" }, status, slack && slack.toggle), check);
    if (slack) el.append(slack.panel);
    const row = { el, status, slack, check, still: "" };
    return row;
  }

  /* ---------- a card ---------- */
  function make(id) {
    const heading = h("h3", { id: "card-" + id, tabindex: "-1" }), checked = h("span", { class: "mid" }), note = h("p", { class: "mid" });
    const again = h("button", { type: "button", class: "link", onclick: () => load(card, again) }, "Try again");
    const facts = h("dl", {}), folders = h("dd", {}), notSetUp = h("dd", {});
    const card = { id, got: null, failed: "", asked: false, reads: 0, heading, checked, note, again, facts, folders, rows: new Map(),
      el: h("section", { class: "card", "aria-labelledby": "card-" + id }, h("div", { class: "top" }, heading, checked), note, again, facts) };
    card.fields = FIELDS.map(f => editable(card, f));
    card.first = h("div", { class: "fact" }, h("dt", {}, "Folders"), folders);
    card.last = h("div", { class: "fact" }, h("dt", {}, "Not set up"), notSetUp);
    card.notSetUp = notSetUp;
    return card;
  }
  // asked when Settings opens and after a change, not on every update of the page
  // from: the button that asked; when it goes with the answer, the focus stays in the card
  async function load(card, from) {
    const n = ++card.reads;
    card.asked = true;
    let got = null, why = "";
    try {
      const r = await ctx.get("/api/followups/settings?customer=" + encodeURIComponent(card.id)), body = await r.json();
      if (r.ok) got = body; else why = body.error || "Failed";
    } catch (e) { why = "Server not reachable"; }
    if (n !== card.reads) return;
    if (got) card.got = got;
    card.failed = why;
    draw(card);
    if (from && !visible(from) && (document.activeElement === from || document.activeElement === document.body)) card.heading.focus();
  }
  function draw(card) {
    const got = card.got, l = lists.list(card.id), data = l && l.data;
    const name = (got && got.name) || (d.customers.find(c => c.id === card.id) || {}).name || card.id;
    card.heading.textContent = name;
    card.note.textContent = card.failed ? `The settings could not be read: ${card.failed}` : got ? "" : "Loading…";
    card.again.hidden = !card.failed;
    card.facts.hidden = !got;
    if (!got) { card.note.hidden = false; card.checked.textContent = ""; return; }
    // what the lists read every few seconds is newer than what was asked when Settings opened
    const live = data || got;
    const at = live.checkedAt;
    const last = live.lastError ? "last finished check" : "last check";
    card.checked.textContent = at == null ? "not checked yet" : `${last} ${day(at) === "today" ? clock(at) : dayClock(at)}`;
    const stopped = live.lastError ? `The last check stopped ${dayClock(live.lastError.at)}: ${lower(live.lastError.text)}` : "";
    if (stopped && !card.failed) card.note.textContent = stopped;
    card.note.hidden = !card.note.textContent;
    card.note.className = stopped && !card.failed ? "err" : "mid";

    once(card.folders, [got.folders, d.root], () => (got.folders.length ? got.folders.flatMap((path, i) => [i ? ", " : null,
      h("span", { title: path }, h("span", { "aria-hidden": "true" }, short(path, d.root)), h("span", { class: "sr" }, path))]).filter(Boolean) : ["None listed"]));
    for (const [i, f] of FIELDS.entries()) {
      const one = card.fields[i], text = f.show(got[f.key]);
      if (one.value.textContent !== text) one.value.textContent = text;
      one.change.setAttribute("aria-label", `Change ${f.label} of ${name}`);
    }
    const sources = got.sources.map(s => ({ ...s, ...(data && data.sources.find(x => x.name === s.name)) }));
    const rows = sources.map(s => {
      if (!card.rows.has(s.name)) card.rows.set(s.name, sourceRow(card, s.name));
      const row = card.rows.get(s.name), said = standing(s, { boardProblems: live.boardProblems, channels: data && data.channels }, sources);
      if (s.key !== "missing") row.still = "";
      if (row.still) said.push([row.still, "mid"]);
      once(row.status, said, () => said.map(([text, look]) => h("p", { class: look }, text)));
      row.check.hidden = s.key !== "missing";
      if (row.slack) drawChannels(card, row.slack);
      return row.el;
    });
    card.notSetUp.textContent = got.notSetUp.map(n => SOURCES[n] || n).join(", ");
    place(card.facts, [card.first, ...card.fields.map(f => f.el), ...rows, ...(got.notSetUp.length ? [card.last] : [])]);
  }
  function brokenCard(b) {
    if (!broken.has(b.id)) {
      const why = h("p", { class: "err" });
      broken.set(b.id, { why, el: h("section", { class: "card", "aria-labelledby": "card-" + b.id },
        h("div", { class: "top" }, h("h3", { id: "card-" + b.id }, b.id)), why) });
    }
    const card = broken.get(b.id);
    card.why.textContent = `These settings cannot be used: ${b.error.replace(/\.$/, "")}. Correct it in customer.json.`;
    return card.el;
  }

  return {
    el,
    update(next) {
      d = next;
      const chosen = ctx.customer(), shown = [];
      // a file that is broken for a moment, while it is edited, keeps its card and what was half changed in it
      for (const [id, card] of cards) {
        if (d.customers.some(c => c.id === id)) continue;
        if ((d.brokenCustomers || []).some(b => b.id === id)) card.asked = false; else cards.delete(id);
      }
      for (const c of d.customers.filter(c => !chosen || c.id === chosen)) {
        if (!cards.has(c.id)) cards.set(c.id, make(c.id));
        const card = cards.get(c.id);
        if (!card.asked) load(card);
        draw(card);
        shown.push(card.el);
      }
      if (!chosen) shown.push(...(d.brokenCustomers || []).map(brokenCard));
      place(all, shown);
      el.hidden = !shown.length;
    },
    // for "See Settings" elsewhere: to that customer's card
    focus(id) {
      const card = cards.get(id);
      (card && card.el.isConnected ? card.heading : heading).focus();
    },
    // the next time Settings opens, everything is asked again
    hide() {
      for (const card of cards.values()) { card.asked = false; for (const row of card.rows.values()) row.still = ""; }
    },
    // a value that was changed and is not saved
    typed: () => [...cards.values()].some(card => card.fields.some(f => f.edit && f.edit.control.value !== f.edit.was)),
  };
}

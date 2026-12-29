// Settings: the look, the Slack channels each customer's follow-ups read, the team, phone pushes and the
// hook events. Names and notes come from other people and tools: they go in as text only.

import { h, ago, once, place, prefs } from "./dom.js";

const heading = text => h("h2", {}, text);
const option = ([value, text]) => h("option", { value }, text);
// a saved opening view of the old page still means something
const START = { inbox: "auto", needs: "auto", followups: "auto", board: "work", today: "work" };

export function createSettings(ctx) {
  const { lists } = ctx;
  let d = null;
  const visible = node => !!node.offsetParent;

  /* ---------- the look, kept in this browser ---------- */
  const kept = h("p", { class: "err", role: "alert" });
  // only light or dark is in force without being stored; the other two are read again when they are needed
  const keep = (key, value) => {
    prefs.set(key, value);
    kept.textContent = prefs.get(key, "") === value ? "" : `This browser did not keep the choice${key === "look" ? ": it holds until the page is closed" : ""}.`;
  };
  const choice = (label, options, onchange) => {
    const select = h("select", { "aria-label": label, onchange: () => onchange(select.value) }, ...options.map(option));
    return { row: h("label", { class: "set" }, h("span", {}, label), select), select };
  };
  const look = choice("Light or dark", [["", "As this device"], ["light", "Light"], ["dark", "Dark"]], value => {
    const root = document.documentElement;
    if (value) root.dataset.look = value; else delete root.dataset.look;
    const light = value ? value === "light" : matchMedia("(prefers-color-scheme: light)").matches;
    document.querySelector('meta[name="theme-color"]').content = light ? "#f7f7f7" : "#17171a";
    keep("look", value);
  });
  const start = choice("Opening view", [["auto", "Inbox"], ["office", "Office"], ["work", "Work"]], value => keep("start", value));
  const colours = choice("Room colours", [], value => keep("theme", value));
  look.select.value = prefs.get("look", "");
  const saved = prefs.get("start", "auto");
  start.select.value = START[saved] || saved;

  function drawColours() {
    const own = d.themes || [];
    colours.row.hidden = !own.length;
    once(colours.select, own.map(t => [t.id, t.name]), () => [["", "As built"], ...own.map(t => [t.id, t.name])].map(option));
    colours.select.value = own.some(t => t.id === prefs.get("theme", "")) ? prefs.get("theme", "") : "";
  }

  /* ---------- follow-ups: the channels of each customer ---------- */
  const search = h("input", { type: "search", placeholder: "Search channels", "aria-label": "Search channels", oninput: () => drawChannels() });
  const groups = h("div", {}), blocks = new Map();
  const followups = h("section", {}, heading("Follow-ups"),
    h("p", { class: "mid" }, "The Slack channels that are read. A channel that is switched off is not read from the next check on. What is already on the list stays."),
    search, groups);

  function channelRow(customer, channel) {
    const name = h("span", {}), box = h("input", { type: "checkbox", role: "switch" }), why = h("p", { class: "err", role: "alert" });
    const row = { el: h("div", {}, h("label", { class: "set" }, name, box), why), name, box };
    box.onchange = async () => {
      const on = box.checked, visit = ctx.visits();
      box.disabled = true; why.textContent = "";
      const r = await lists.setChannel(customer, channel, on);
      box.disabled = false;
      if (r.ok) return;
      box.checked = !on; why.textContent = "Not saved: " + r.error;
      // after a switch of customer the lists tell it themselves
      if (visit === ctx.visits() && !visible(why)) ctx.failed(customer, `The switch of the channel ${name.textContent} was not saved: ${r.error}`);
    };
    return row;
  }
  function block(id) {
    let b = blocks.get(id);
    if (!b) {
      const title = h("h3", {}), note = h("p", { class: "mid" }), list = h("div", {});
      blocks.set(id, b = { el: h("div", {}, title, note, list), title, note, list, rows: new Map() });
    }
    return b;
  }
  function drawChannels() {
    const chosen = ctx.customer(), words = search.value.trim().toLowerCase(), shown = [];
    let many = 0;
    for (const c of d.customers.filter(c => !chosen || c.id === chosen)) {
      const l = lists.list(c.id), data = l && l.data;
      if (data && !data.sources.some(s => s.name === "slack")) continue;
      const b = block(c.id), all = data ? [...data.channels].sort((a, z) => a.name.localeCompare(z.name)) : [];
      const found = all.filter(x => x.name.toLowerCase().includes(words));
      many += all.length;
      b.title.textContent = c.name;
      b.note.textContent = !data ? (l && l.failed ? "The channels could not be read: " + l.failed : "Loading…")
        : !all.length ? "No channels known yet. They appear after a check that reads Slack." : !found.length ? "No channel has that name." : "";
      b.note.hidden = !b.note.textContent;
      place(b.list, found.map(x => {
        if (!b.rows.has(x.id)) b.rows.set(x.id, channelRow(c.id, x.id));
        const row = b.rows.get(x.id);
        row.name.textContent = x.name;
        if (!row.box.disabled) row.box.checked = x.on;
        return row.el;
      }));
      shown.push(b.el);
    }
    place(groups, shown);
    followups.hidden = !shown.length;
    search.hidden = many < 2 && !words;
  }

  /* ---------- the team, saved to config.json on the computer that runs the office ---------- */
  const agents = h("div", {}), said = h("p", { role: "status" });
  let built = false;
  function agent(r) {
    const text = (key, label) => h("label", {}, label, h("input", { type: "text", "data-k": key, value: r[key] || "" }));
    const pick = (key, label, options) => {
      const select = h("select", { "data-k": key }, ...options.map(option));
      select.value = r[key] || "";
      return h("label", {}, label, select);
    };
    const robot = h("input", { type: "checkbox", "data-k": "robot" });
    robot.checked = !!r.robot;
    const technical = h("details", { class: "advanced" }, h("summary", {}, "Advanced"), h("div", { class: "fields" },
      text("file", "Report file"), pick("tool", "Tool", [["", "Claude Code"], ["codex", "Codex"], ["antigravity", "Antigravity"]]),
      text("match", "Prompt word"), h("label", { class: "check" }, robot, "Robot")),
      h("p", { class: "mid" }, "“Report file” is the name of the report an agent writes in a ticket folder (builder.md is “builder”) and its agent type. For Codex or Antigravity entries, “Prompt word” picks the entry whose word is in the session's prompt."));
    // the agents below move up into its place, under the pointer
    const remove = h("button", { type: "button", class: "b soft", onclick: () => { ctx.hold(); box.remove(); mark(); } }, "Remove");
    const summary = h("summary", {}), box = h("details", { class: "agent" }, summary, h("div", { class: "fields" },
      text("name", "Name"), text("role", "Role"), pick("room", "Room", d.rooms.map(x => [x, x])), technical, remove));
    const title = () => {
      const value = k => box.querySelector(`[data-k="${k}"]`).value;
      summary.replaceChildren(h("b", {}, value("name") || "New agent"), h("span", { class: "mid" }, [value("role"), value("room")].filter(Boolean).join(" · ")));
    };
    box.oninput = title;
    title();
    return box;
  }
  const read = () => [...agents.children].map(box => Object.fromEntries([...box.querySelectorAll("[data-k]")].map(x =>
    [x.dataset.k, x.type === "checkbox" ? x.checked : x.value])));
  // what is on disk, as far as this page knows; anything else is not saved yet
  let onDisk = [];
  const unsaved = h("span", { class: "unsaved", hidden: "" }, h("span", { class: "mid" }, "Not saved yet"),
    h("button", { type: "button", class: "link", onclick: () => { ctx.hold(); show(onDisk); } }, "Undo changes"));
  function mark() { unsaved.hidden = JSON.stringify(read()) === JSON.stringify(onDisk); }
  function show(entries) { agents.replaceChildren(...entries.map(agent)); said.textContent = ""; mark(); }
  agents.oninput = mark;
  async function save(roster) {
    said.className = "mid"; said.textContent = "Saving…";
    const r = await ctx.post("/api/roster", { roster });
    said.className = r.ok ? "good" : "err";
    said.textContent = r.ok ? "Saved." : (r.error || "Failed");
    if (r.ok && roster) { onDisk = roster; mark(); }
    if (!r.ok && !visible(said)) ctx.failed("", `The team was not saved: ${said.textContent}`);
    return r.ok;
  }
  const add = h("button", { type: "button", class: "b", onclick: () => {
    const box = agent({ room: d.rooms[d.rooms.length - 1] });
    agents.append(box); box.open = true; mark();
    box.querySelector(".advanced").open = true;      // without a report file it cannot be saved
    box.querySelector("input").focus();
  } }, "Add an agent");
  const usual = h("button", { type: "button", class: "b soft", onclick: async () => {
    if (!confirm("Replace your team with the default one? Your changes are lost.") || !await save(null)) return;
    built = false; await ctx.tick();
  } }, "Reset to the default team");
  const team = h("section", {}, heading("Team"),
    h("p", { class: "mid" }, "Who sits in the office. Saved to config.json on the computer that runs the office."),
    agents, h("div", { class: "do" }, add, h("button", { type: "button", class: "b main", onclick: () => save(read()) }, "Save team"), unsaved, usual), said);
  function drawTeam() {
    team.hidden = !d.roster;
    if (built || !d.roster) return;          // built once: a live update must not wipe what you are typing
    built = true;
    agents.replaceChildren(...d.roster.map(agent));
    onDisk = read(); mark();
  }

  /* ---------- phone pushes ---------- */
  const topic = h("code", {}), sent = h("p", { role: "status" });
  const test = h("button", { type: "button", class: "b", onclick: async () => {
    sent.className = "mid"; sent.textContent = "Sending…"; test.disabled = true;
    const r = await ctx.post("/api/notify-test", {});
    test.disabled = false;
    sent.className = r.ok ? "good" : "err"; sent.textContent = r.ok ? "Sent. It should reach your phone within a few seconds." : (r.error || "Failed");
  } }, "Send a test");
  const on = h("div", { class: "block" }, h("p", { class: "mid" }, "A push goes out when a new question opens. To receive it, install the ntfy app on your phone and subscribe to this address:"),
    h("p", {}, topic), h("div", { class: "do" }, test), sent);
  const off = h("p", { class: "mid" }, "Off. Set notify.ntfy_url in config.json to turn it on.");

  /* ---------- the raw hook events, for when something does not show up ---------- */
  const events = h("div", {});
  const filter = h("input", { type: "search", placeholder: "Filter: a tool, an event, a folder…", "aria-label": "Filter hook events",
    oninput: () => { if (events.childNodes.length) loadHooks(); } });
  const load = h("button", { type: "button", class: "b", onclick: () => { load.textContent = "Refresh"; loadHooks(); } }, "Show the last events");
  async function loadHooks() {
    let data = null;
    try { const r = await ctx.get("/api/hooks"); data = r.ok ? await r.json() : null; } catch (e) {}
    if (!data) return events.replaceChildren(h("p", { class: "err" }, "Could not read the hook events."));
    const words = filter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const list = data.events.filter(e => words.every(w => [e.tool, e.event, e.session, e.folder, e.machine, e.agent, e.note].join(" ").toLowerCase().includes(w)));
    const seen = Object.entries(data.seen).map(([tool, s]) => `${tool}: ${s.count} since the office started, last ${ago(s.last, data.now)}`).join(" · ");
    events.replaceChildren(h("p", { class: "mid" }, seen || "No hook event has arrived since the office started."),
      list.length ? h("div", { class: "scroll" }, h("table", {}, h("tr", {}, ...["When", "Tool", "Event", "Session", "Folder", "Detail"].map(x => h("th", {}, x))),
        ...list.map(e => h("tr", {}, ...[new Date(e.ts * 1000).toLocaleTimeString([], { hourCycle: "h23" }), e.tool, e.event, e.session, e.folder + (e.machine ? " @" + e.machine : ""),
          [e.agent, e.note].filter(Boolean).join(" · ")].map(x => h("td", {}, x)))))) : h("p", { class: "mid" }, "Nothing matches."));
  }

  const el = h("section", { class: "settings", id: "view-settings" }, h("div", { class: "wrap" }, h("h1", { class: "sr" }, "Settings"),
    h("section", {}, heading("Look"), h("p", { class: "mid" }, "Kept in this browser only."), look.row, start.row, colours.row, kept),
    followups, team,
    h("section", {}, heading("Phone pushes"), on, off),
    h("section", {}, h("details", { class: "advanced hooks" }, h("summary", {}, heading("Advanced")), h("h3", {}, "Hook events"),
      h("p", { class: "mid" }, "The last 300 events as the tools sent them: which tool, which event, which session and folder. No prompts and no replies. For when a session does not show up."),
      h("div", { class: "block" }, filter, h("div", { class: "do" }, load), events)))));

  return {
    el,
    update(all) {
      d = all;
      drawColours(); drawChannels(); drawTeam();
      const notify = d.notify || {};
      on.hidden = !notify.enabled; off.hidden = !!notify.enabled;
      topic.textContent = notify.topic || "";
    },
    show() {},
    typed: () => !unsaved.hidden,              // a change of the team
  };
}

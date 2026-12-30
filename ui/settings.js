// Settings: the look, notifications (see push.js), a card per customer (see customers.js), the team and the hook events.
// Names and notes come from other people and tools: they go in as text only.

import { h, ago, once, prefs } from "./dom.js";
import { createCustomers } from "./customers.js";
import { createPush } from "./push.js";

const heading = text => h("h2", {}, text);
const option = ([value, text]) => h("option", { value }, text);
// a saved opening view of the old page still means something
const START = { inbox: "auto", needs: "auto", followups: "auto", board: "work", today: "work" };

export function createSettings(ctx) {
  let d = null;
  const visible = node => !!node.offsetParent;
  const customers = createCustomers(ctx);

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

  /* ---------- notifications: of the app itself, and through ntfy ---------- */
  const twice = h("p", { class: "mid", hidden: "" }, "With both on, you get each question twice.");
  const push = createPush(ctx, any => { twice.hidden = !any; });
  const topic = h("code", {}), sent = h("p", { role: "status" });
  const test = h("button", { type: "button", class: "b", onclick: async () => {
    sent.className = "mid"; sent.textContent = "Sending…"; test.disabled = true;
    const r = await ctx.post("/api/notify-test", {});
    test.disabled = false;
    sent.className = r.ok ? "good" : "err"; sent.textContent = r.ok ? "Sent. It should reach your phone within a few seconds." : (r.error || "Failed");
  } }, "Send a test");
  const on = h("div", { class: "block" }, h("p", { class: "mid" }, "A push goes out when a new question opens, also with the notifications above off. To receive it, install the ntfy app on your phone and subscribe to this address:"),
    h("p", {}, topic), twice, h("div", { class: "do" }, test), sent);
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

  /* ---------- the screen, to send as a picture when something sits wrong on a device. Nothing is sent from here. ---------- */
  const facts = h("table", { class: "screen-facts" });
  const insets = h("div", { style: "position:fixed;visibility:hidden;pointer-events:none;" +
    ["top", "right", "bottom", "left"].map(side => `padding-${side}:env(safe-area-inset-${side})`).join(";") });
  function drawScreen() {
    if (!globalThis.screen) return;
    const size = (w, h) => `${Math.round(w)} × ${Math.round(h)}`, edge = globalThis.getComputedStyle?.(insets);
    const rows = [["Screen", size(screen.width, screen.height)], ["Window", size(innerWidth, innerHeight)],
      ["Visible height", String(Math.round(globalThis.visualViewport?.height ?? innerHeight))],
      ...["Top", "Right", "Bottom", "Left"].map(side => [`Safe area ${side.toLowerCase()}`, String(parseFloat(edge?.["padding" + side]) || 0)]),
      ["Opened as", navigator.standalone || matchMedia("(display-mode: standalone)").matches ? "Home Screen app" : "Browser"],
      ["Pixel ratio", String(Math.round(devicePixelRatio * 100) / 100)]];
    once(facts, rows, () => rows.map(([name, value]) => h("tr", {}, h("th", {}, name), h("td", {}, value))));
  }
  addEventListener("resize", drawScreen);
  globalThis.visualViewport?.addEventListener("resize", drawScreen);

  const el = h("section", { class: "settings", id: "view-settings" }, h("div", { class: "wrap" }, h("h1", { class: "sr" }, "Settings"),
    // two halves, which stand side by side on an opened screen
    h("div", { class: "half" }, h("section", {}, heading("Look"), h("p", { class: "mid" }, "Kept in this browser only."), look.row, start.row, colours.row, kept),
    h("section", {}, heading("Notifications"), push.el, h("h3", {}, "ntfy"), on, off),
    customers.el), h("div", { class: "half" }, team,
    h("section", {}, h("details", { class: "advanced hooks" }, h("summary", {}, heading("Advanced")), h("h3", {}, "Hook events"),
      h("p", { class: "mid" }, "The last 300 events as the tools sent them: which tool, which event, which session and folder. No prompts and no replies. For when a session does not show up."),
      h("div", { class: "block" }, filter, h("div", { class: "do" }, load), events),
      h("h3", {}, "Screen"), h("p", { class: "mid" }, "What this device gives the page. Nothing is sent anywhere."), facts, insets)))));

  return {
    el,
    update(all) {
      d = all;
      drawColours(); customers.update(all); drawTeam(); drawScreen();
      const notify = d.notify || {};
      on.hidden = !notify.enabled; off.hidden = !!notify.enabled;
      topic.textContent = notify.topic || "";
    },
    show: push.show,
    wake: push.wake,
    focus: customers.focus,
    hide() { push.hide(); customers.hide(); },
    typed: () => !unsaved.hidden || customers.typed(),        // a change of the team, or of a customer
  };
}

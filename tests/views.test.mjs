// The real page in a made-up browser (tests/fakedom.mjs): what a click that jumps may do next, and what the views keep and show.
import assert from "node:assert/strict";
import test from "node:test";

import { readFileSync } from "node:fs";
import vm from "node:vm";

import { browser, fakeDevice } from "./fakedom.mjs";
import { createApp } from "../ui/app.js";
import { markdown } from "../ui/markdown.js";

const NOW = Math.floor(new Date(2026, 0, 15, 12).getTime() / 1000);
const WS = "/w/acme/api";
const session = (address, name, status, more) => ({ address, name, status, turn: 7, agent: "claude", cwd: WS, customer: "acme", parent: null, ...more });
const target = t => ({ address: t.address, label: t.name, status: t.status, cwd: t.cwd, customer: t.customer, child: false, muted: false });
const question = (id, address, name, more) => ({ id, address, name, kind: "blocked", ask: true, title: `May ${name}?`, askedAt: NOW - 300, customer: "acme",
  screen: "Do you want to proceed?\n❯ 1. Yes\n  2. No", options: [{ key: "1", label: "Yes" }, { key: "2", label: "No" }], mark: "m" + id, viewOnly: false, ...more });
const report = (file, ago, status = null, why = "") => ({ file, agent: { "builder.md": "Bo", "reviewer.md": "Remy", "brief.md": "Cora" }[file], mtime: NOW - ago, status, why, round: 1 });
const ticket = (id, reports) => ({ id, title: "Ticket " + id, mtime: Math.max(...reports.map(r => r.mtime)), cost: 0, reports });

function made(change = x => x) {
  const terminals = [session("t1", "alpha", "blocked"), session("t2", "beta", "working"), session("t3", "gamma", "idle"), session("t4", "delta", "idle")];
  return change({
    now: NOW, mode: { herdr: true }, canStart: true, canFocus: false, startWith: "claude", herdrError: null, warnings: [], stuck: [],
    customers: [{ id: "acme", name: "Acme" }, { id: "globex", name: "Globex" }], brokenCustomers: [], templates: [], themes: [], notify: {},
    rooms: ["Lead", "Workshop"], roster: [{ file: "coordinator", name: "Cora", role: "coordinator", room: "Lead", robot: false, tool: "", match: "" },
      { file: "builder", name: "Bo", role: "builder", room: "Workshop", robot: false, tool: "", match: "" }],
    usage: { windows: [] }, codex: null, week: [], night: null, today: { events: [], waited: { count: 0, total: 0, longest: 0 } },
    cost: { today: 13.55, week: 61.2, unassigned: 0, byProject: [{ project: "api", customer: "acme", today: 13.55, week: 61.2 }],
      byCustomer: [{ customer: "acme", today: 11, week: 50 }, { customer: "globex", today: 2.55, week: 11.2 }] },
    terminals, targets: terminals.map(target),
    workspaces: [{ customer: "acme", repo: "api", path: WS, needs: [], tickets: [
      ticket("A-1", [report("brief.md", 900), report("builder.md", 600, "pass", "81aa03f"), report("reviewer.md", 120, "fail", "rounding error · 81aa03f")]),
      ticket("A-2", [report("builder.md", 60, "pass")])] }],
    agents: [
      { name: "Cora", role: "coordinator", state: "blocked", now: [{ ticket: "A-1", address: "t1", status: "blocked", via: "terminal" }] },
      { name: "Bo", role: "builder", state: "working", now: [{ ticket: "A-1", via: "report", mtime: NOW - 60, repo: "api", customer: "acme" },
        { ticket: "A-2", via: "subagent", mtime: NOW - 30, status: "working" }] },
      { name: "Vera", role: "verifier", state: "blocked", now: [{ ticket: "A-2", address: "t9", status: "blocked", via: "terminal" }] }],
    questions: { open: [question("q1", "t1", "alpha")], history: [] },
  });
}
const emptyList = id => ({ level: "draft", checkedAt: NOW, plannedAt: 1, workedAt: NOW, running: false, left: 0, notJudged: "", lastError: null,
  boardProblems: [], sources: [], channels: [], closedForYou: [], closedByYou: [], later: [], parts: { waiting_on_you: [], to_do: [], waiting_on_them: [], news: [] } });
const FILES = { id: "A-1", files: [
  { file: "brief.md", mtime: NOW - 900, text: "the brief", cut: false }, { file: "builder.md", mtime: NOW - 600, text: "built", cut: false },
  { file: "reviewer-opus.md", mtime: NOW - 60, text: "a note", cut: false }, { file: "reviewer.md", mtime: NOW - 120, text: "Status: fail · 81aa03f", cut: false }] };

/* The page as it is, opened on one view. room: what the Office gets instead of the 3D room. */
async function open(view, { state = made(), phone = false, touch = false, customer = "", loadRoom, build, installed, session, list = emptyList, settings, push, device, prefs = {} } = {}) {
  let current = state;
  const room = { visible: [], onSelect: null };
  const page = browser({ state: () => current, list, settings, ticket: () => FILES, hash: "#" + view, phone, touch, installed, session, push, device });
  for (const [k, v] of Object.entries(prefs)) localStorage.setItem("office." + k, v);
  if (customer) localStorage.setItem("office.customer", customer);
  const createOffice = (stage, { onSelect }) => { room.onSelect = onSelect;
    return { update() {}, setFrontDesk() {}, setSelected() {}, resize() {}, dispose() {}, setVisible: v => room.visible.push(v) }; };
  page.room = room;
  page.ctx = createApp("token", { loadRoom: loadRoom || (async () => ({ createOffice })), build });
  page.next = async change => { if (change) current = change(current); await page.ctx.tick(); await page.settle(); };
  await page.settle();
  page.clock += 5000;
  return page;
}
const lines = page => page.view("work").querySelectorAll(".session").filter(l => l.offsetParent);
const line = (page, name) => lines(page).find(l => l.querySelector("strong").textContent === name);
const panel = line => line.parentNode.children[1];
const later = (page, ms = 1100) => { page.clock += ms; };
const press = async (page, within, text) => {
  const [button] = page.buttons(within, text);
  assert.ok(button, `no button "${text}"`);
  assert.ok(page.click(button), `"${text}" was swallowed`);
  await page.settle();
  return button;
};

// The second click of a double click lands on whatever lies there now: nothing gets it for a second, then all works.
function shut(page, what) {
  const at = page.clock, probe = document.createElement("button");
  let pressed = 0;
  probe.onclick = () => pressed++;
  for (const ms of [0, 300, 900, 999]) {
    page.clock = at + ms;
    assert.equal(page.click(probe), false, `${what}: a click after ${ms} ms gets through`);
    for (const b of document.getElementById("main").querySelectorAll("button")) assert.equal(page.click(b), false, `${what}: "${b.textContent}" at ${ms} ms`);
  }
  page.clock = at + 1000;
  assert.equal(page.click(probe), true, `${what}: still shut after a second`);
  assert.equal(pressed, 1);
  assert.deepEqual(page.posted, [], `${what}: something was sent`);
}

test("answer_in_inbox_on_work_opens_that_question_and_holds", async () => {
  for (const phone of [false, true]) {
    const page = await open("work", { phone, state: made(d => ({ ...d, questions: { open: [question("q0", "t5", "older", { askedAt: NOW - 900 }),
      question("q1", "t1", "alpha")], history: [] } })) });
    page.click(line(page, "alpha")); later(page);
    await press(page, page.view("work"), "Answer in Inbox");
    assert.equal(page.shown(), "inbox");
    assert.equal(page.view("inbox").querySelector("h2[tabindex]").textContent, "May alpha?", "not the one on top of the list");
    assert.deepEqual(page.history.entries, phone ? ["#inbox", "(item)"] : ["#inbox"], "Back returns to Work, on a phone by way of the list");
    shut(page, "Answer in Inbox");
  }
});

test("a_stopped_agent_in_the_office_panel_holds", async () => {
  const page = await open("office");
  const stopped = page.view("office").querySelectorAll(".line").find(l => l.textContent.includes("alpha"));
  page.click(stopped); await page.settle();
  assert.equal(page.shown(), "inbox");
  assert.deepEqual(page.history.entries, ["#inbox"]);
  shut(page, "stopped line");
});

test("answer_in_inbox_of_an_agent_holds_and_so_do_the_details_that_slide_in", async () => {
  const page = await open("office");
  page.room.onSelect("Cora"); await page.settle();
  shut(page, "details opened");
  later(page);
  await press(page, page.view("office"), "Answer in Inbox");
  assert.equal(page.shown(), "inbox");
  shut(page, "agent details");
  const back = await open("office");
  for (const name of ["Vera", "Bo"]) {
    back.click(back.view("office").querySelectorAll(".line").find(l => l.textContent.includes(name)));
    shut(back, `the line of ${name}`);
    later(back);
  }
});

test("the_project_managers_figure_holds_though_it_opens_no_question", async () => {
  const page = await open("office", { phone: true });
  page.room.onSelect("pm:acme"); await page.settle();
  assert.equal(page.shown(), "inbox");
  assert.deepEqual(page.history.entries, ["#inbox"]);
  shut(page, "front desk");
});

test("the_lines_that_move_the_page_hold", async () => {
  const away = await open("inbox", { phone: true, customer: "globex" });
  await press(away, away.view("inbox"), /Show all customers/);
  shut(away, "elsewhere line");

  const page = await open("work");
  page.ctx.failed("", "something was not saved");
  await press(page, document.getElementById("warn"), "Dismiss");
  shut(page, "warnings");
  later(page);
  page.click(page.view("work").querySelector(".ticket"));
  shut(page, "a ticket opens");
  later(page);
  await press(page, page.view("work").querySelector("dialog"), "Close");
  page.click(line(page, "beta")); later(page);
  await press(page, page.view("work"), "Show its tickets");
  shut(page, "Show its tickets");
});

// a made-up layout: a line is 44 high, an open panel adds 356
function measure(page) {
  const view = page.view("work");
  for (const l of view.querySelectorAll(".session")) l.getBoundingClientRect = () => {
    let y = 0;
    for (const wrap of l.parentNode.parentNode.children) { if (wrap === l.parentNode) break; y += wrap.children[1].hidden ? 44 : 400; }
    return { top: y - view.scrollTop };
  };
  return view;
}

test("one_session_panel_at_a_time_and_its_text_stays", async () => {
  const page = await open("work"), view = measure(page);
  page.click(line(page, "alpha"));
  later(page);
  page.click(line(page, "beta"));
  assert.deepEqual(lines(page).map(l => [l.querySelector("strong").textContent, !panel(l).hidden]).filter(x => x[1]), [["beta", true]]);
  panel(line(page, "beta")).querySelector("textarea").value = "half a sentence";
  shut(page, "the panel above closed and the line could not stay where it was");
  later(page);
  view.scrollTop = 500;
  page.click(line(page, "alpha"));      // above beta: nothing to make up for
  later(page);
  view.scrollTop = 500;
  const there = line(page, "beta").getBoundingClientRect().top;
  page.click(line(page, "beta"));
  assert.equal(line(page, "beta").getBoundingClientRect().top, there, "the page scrolls so that the line stays under the pointer");
  assert.equal(page.click(line(page, "beta")), true, "it did not move, so nothing waits");
  later(page);
  page.click(line(page, "beta"));
  assert.equal(panel(line(page, "beta")).querySelector("textarea").value, "half a sentence");
});

test("an_ended_session_keeps_its_text_to_itself", async () => {
  const page = await open("work"), without = d => ({ ...d, terminals: d.terminals.filter(t => t.address !== "t2"), targets: d.targets.filter(t => t.address !== "t2") });
  page.click(line(page, "beta"));
  panel(line(page, "beta")).querySelector("textarea").value = "drop the test table";
  page.click(line(page, "beta"));
  page.click(line(page, "beta"));
  await page.next(without);
  // the same tool in the same folder gets the address
  await page.next(d => ({ ...d, terminals: [...d.terminals, session("t2", "other", "working")], targets: [...d.targets, target(session("t2", "other", "working"))] }));
  later(page);
  const ended = panel(line(page, "beta")), other = panel(line(page, "other"));
  assert.equal(line(page, "beta").querySelector(".says").textContent.startsWith("ended"), true);
  assert.equal(other.querySelector("textarea").value, "");
  assert.equal(ended.querySelector("textarea").value, "drop the test table");
  assert.ok(page.buttons(ended, "Copy text").length, "Copy text on the ended line");
  assert.equal(page.buttons(ended, "Send").length, 0);
});

test("today_in_figures_and_idle_sessions_folded", async () => {
  const page = await open("work"), view = page.view("work");
  const figures = view.querySelector(".figures").children.map(c => c.textContent);
  assert.equal(figures.length, 3);
  assert.match(figures[0], /^1passed today$/);
  assert.match(figures[1], /^1failed$/);
  assert.equal(view.querySelector(".figures").children[1].querySelector("b").className, "red");
  assert.match(figures[2], /\$13\.55.*today · \$61\.20 in 7 days/);
  assert.doesNotMatch(view.textContent, /main sessions only/i, "not said of figures that hold the subagents");
  assert.doesNotMatch(view.textContent, /need you/);

  assert.deepEqual(lines(page).map(l => l.querySelector("strong").textContent), ["alpha", "beta"]);
  assert.match(view.textContent, /2 idle/);
  const toggle = view.querySelectorAll(".fold").flatMap(f => page.buttons(f, "Show"))[0];
  page.click(toggle);
  assert.deepEqual(lines(page).map(l => l.querySelector("strong").textContent), ["alpha", "beta", "gamma", "delta"]);
  assert.equal(toggle.textContent, "Hide");

  // the figure shows the group: whatever hid it goes, the page moves there and holds
  page.click(line(page, "beta"));
  later(page);
  await press(page, view, "Show its tickets");
  later(page);
  view.querySelector("select").value = "";
  view.scrollTop = 0;
  page.click(view.querySelector(".figures").children[1]);
  assert.ok(view.scrollTop > 0, "jumped to the group");
  shut(page, "the failed figure");

  const calm = await open("work", { state: made(d => ({ ...d, workspaces: [] })) });
  assert.equal(calm.view("work").querySelector(".figures").children[1].querySelector("b").className, "");
});

test("a_panel_that_is_open_keeps_its_line_out_of_the_fold", async () => {
  const page = await open("work");
  page.click(line(page, "beta"));
  await page.next(d => ({ ...d, terminals: d.terminals.map(t => (t.address === "t2" ? { ...t, status: "idle" } : t)),
    targets: d.targets.map(t => (t.address === "t2" ? { ...t, status: "idle" } : t)) }));
  assert.deepEqual(lines(page).map(l => l.querySelector("strong").textContent), ["alpha", "beta"]);
});

const names = page => lines(page).map(l => l.querySelector("strong").textContent);
const fold = page => page.view("work").querySelector(".fold");
const status = (address, value) => d => ({ ...d, terminals: d.terminals.map(t => (t.address === address ? { ...t, status: value } : t)),
  targets: d.targets.map(t => (t.address === address ? { ...t, status: value } : t)) });

test("on_a_narrow_window_working_sessions_are_folded_too", async () => {
  const page = await open("work", { phone: true });
  assert.deepEqual(names(page), ["alpha"], "only the one that is stopped");
  assert.equal(fold(page).querySelector("h3").textContent, "1 working, 2 idle");
  await press(page, fold(page), "Show");
  assert.deepEqual(names(page), ["alpha", "beta", "gamma", "delta"]);
  await page.next();
  assert.equal(names(page).length, 4, "what was unfolded stays so");
  // an open panel, or typed text, is never folded away
  later(page);
  page.click(line(page, "beta"));
  later(page);
  await press(page, fold(page), "Hide");
  assert.deepEqual(names(page), ["alpha", "beta"]);
  assert.equal(panel(line(page, "beta")).hidden, false);
  assert.equal(fold(page).querySelector("h3").textContent, "2 idle");
  page.type(panel(line(page, "beta")).querySelector("textarea"), "half a sentence");
  later(page);
  page.click(line(page, "beta"));
  await page.next();
  assert.deepEqual(names(page), ["alpha", "beta"], "closed, but typed");
  // nobody waits: the line alone
  const calm = await open("work", { phone: true, state: made(status("t1", "working")) });
  assert.deepEqual(names(calm), []);
  assert.equal(fold(calm).querySelector("h3").textContent, "2 working, 2 idle");
  // long on one turn: open to see with its time, also when it gets there while a panel is open
  const long = d => ({ ...d, stuck: [{ address: "t2", minutes: 47 }] });
  const stuck = await open("work", { phone: true, state: made(long) });
  assert.deepEqual(names(stuck), ["alpha", "beta"]);
  assert.match(line(stuck, "beta").textContent, /working 47 min on one turn/);
  const opened = await open("work", { phone: true });
  opened.click(line(opened, "alpha"));
  await opened.next(long);
  assert.deepEqual(names(opened), ["alpha", "beta"]);
  const broken = await open("work", { phone: true, state: made(status("t3", "error")) });
  assert.deepEqual(names(broken), ["alpha", "gamma"], "stopped on an error is stopped");
});

test("folding_the_screen_folds_the_working_sessions_and_keeps_the_open_one", async () => {
  const page = await open("work");
  assert.deepEqual(names(page), ["alpha", "beta"]);
  page.width(true);
  assert.deepEqual(names(page), ["alpha"]);
  page.width(false);
  assert.deepEqual(names(page), ["alpha", "beta"]);
  page.click(line(page, "beta"));
  const field = panel(line(page, "beta")).querySelector("textarea");
  page.type(field, "go on");
  page.width(true);
  assert.deepEqual(names(page), ["alpha", "beta"]);
  assert.equal(document.activeElement, field);
  // an idle session with an open panel: Hide, unfold, and back
  const phone = await open("work", { phone: true });
  await press(phone, fold(phone), "Show");
  later(phone);
  phone.click(line(phone, "gamma"));
  later(phone);
  await press(phone, fold(phone), "Hide");
  for (const narrow of [false, true]) {
    phone.width(narrow);
    assert.ok(names(phone).includes("gamma"), narrow ? "folded again" : "unfolded");
    assert.equal(panel(line(phone, "gamma")).hidden, false);
  }
});

test("on_a_narrow_window_a_folded_session_that_stops_shows_below_the_open_panel", async () => {
  const page = await open("work", { phone: true });
  page.click(line(page, "alpha"));
  await page.next(status("t2", "blocked"));
  assert.deepEqual(names(page), ["alpha", "beta"]);
  await page.next(status("t3", "blocked"));
  assert.deepEqual(names(page), ["alpha", "beta", "gamma"], "nothing above it moves");
});

/* a node as data: ["tag", ...children], a link with its address */
const tree = n => (n.data !== undefined ? n.data : n.tagName === "A" ? ["a " + n.getAttribute("href"), ...n.childNodes.map(tree)]
  : [n.tagName.toLowerCase(), ...n.childNodes.map(tree)]);
const md = text => markdown(text).map(tree);

test("markdown_of_a_report_becomes_formatted_text", async () => {
  await open("work");
  assert.deepEqual(md("# Bo (builder)\n\nStatus: **pass** and *fine*, `a_b*c`\non two lines  \nbroken, snake_case_name stays\n\n---\n> quoted\n> - in it"), [
    ["h4", "Bo (builder)"],
    ["p", "Status: ", ["strong", "pass"], " and ", ["em", "fine"], ", ", ["code", "a_b*c"], "\non two lines", ["br"], "broken, snake_case_name stays"],
    ["hr"], ["blockquote", ["p", "quoted"], ["ul", ["li", ["p", "in it"]]]],
  ]);
  assert.deepEqual(md("- one\n  more\n  - nested\n    1. deeper\n- two\n\n3. three\n4. four\n\n```js\nif (a) {\n\n# no heading\n```\n    indented"), [
    ["ul", ["li", ["p", "one\nmore"], ["ul", ["li", ["p", "nested"], ["ol", ["li", ["p", "deeper"]]]]]], ["li", ["p", "two"]]],
    ["ol", ["li", ["p", "three"]], ["li", ["p", "four"]]],
    ["pre", ["code", "if (a) {\n\n# no heading"]], ["pre", ["code", "indented"]],
  ]);
  assert.equal(markdown("3. three")[0].getAttribute("start"), "3");
  // what can be wider than the screen takes the focus and has a name
  assert.deepEqual(markdown("|a|\n|-|\n\n```\nx\n```\n\n    y").map(n => [n.getAttribute("tabindex"), n.getAttribute("role"), n.getAttribute("aria-label")]),
    [["0", "group", "Table"], ["0", "group", "Code"], ["0", "group", "Code"]]);
  assert.deepEqual(md("| a | b |\n|---|:-:|\n| `x\\|y` | 2 | 3 |\n| 4 |\nafter"), [
    ["div", ["table", ["thead", ["tr", ["th", "a"], ["th", "b"]]], ["tbody", ["tr", ["td", ["code", "x|y"]], ["td", "2"], ["td", "3"]], ["tr", ["td", "4"]]]]],
    ["p", "after"],
  ]);
  assert.deepEqual(md("***both*** and 2 * 3 * 4 and [**the** MR](https://x.test/a_(b)) or <http://x.test/c>, or (https://x.test/d_e)."), [
    ["p", ["strong", ["em", "both"]], " and 2 * 3 * 4 and ", ["a https://x.test/a_(b)", ["strong", "the"], " MR"], " or ",
      ["a http://x.test/c", "http://x.test/c"], ", or (", ["a https://x.test/d_e", "https://x.test/d_e"], ")."],
  ]);
  // a link that is a line by itself is marked: a finger gets more room for it
  const alone = text => markdown(text).flatMap(n => n.querySelectorAll("a")).map(a => a.className === "alone");
  assert.deepEqual(alone("- [a](https://x.test)\n- **https://x.test/b**.\n- see https://x.test/c\n\nhttps://x.test/d  \nmore https://x.test/e\\\n<https://x.test/f>"),
    [true, true, false, true, false, true]);
  assert.deepEqual(alone("| https://x.test | https://x.test and more |\n|-|-|\ntext\nhttps://x.test"), [true, false, false]);
  const [link] = markdown("[a](https://x.test)")[0].children;
  assert.deepEqual([link.getAttribute("target"), link.getAttribute("rel")], ["_blank", "noopener noreferrer"]);
});

test("markdown_makes_no_html_and_no_link_but_http_and_https", async () => {
  await open("work");
  for (const text of ["<img src=x onerror=alert(1)>", "<a href=\"https://x.test\">", "<script>alert(1)</script>", "[a](javascript:alert(1))",
    "[a](data:text/html,x)", "[a](/api/state)", "[a](//x.test)", "<javascript:alert(1)>", "![pic](x.png)"]) {
    const [p] = markdown(text);
    assert.deepEqual([p.tagName, p.textContent], ["P", text]);
    assert.deepEqual(p.querySelectorAll("img,script").length, 0, text);
    if (!text.includes("https:")) assert.equal(p.querySelectorAll("a").length, 0, text);
  }
});

test("markdown_that_is_broken_or_very_long_neither_throws_nor_hangs", async () => {
  await open("work");
  const long = part => part.repeat(Math.ceil(300_000 / part.length));
  for (const part of ["*", "**a ", "*a", "a*", "_a **b ", "`", "`a``", "[", "[a](", "](", "<http://", "http://", "(", "> ", ">", "- ", "  - a\n", "- a\n\n", "\n", " ",
    "a  \n", "#", "# ", "|", "a|b\n-|-\n", "```\n", "\\", "- a\n" + " ".repeat(40) + "b\n", "x "]) {
    for (const text of [long(part), "a" + long(" ") + "\u2028" + part]) {
      const at = performance.now();
      const nodes = markdown(text);
      assert.ok(performance.now() - at < 2000, `${JSON.stringify(part)} took ${Math.round(performance.now() - at)} ms`);
      assert.ok(Array.isArray(nodes));
    }
  }
  assert.equal(markdown("**open and `never closed")[0].textContent, "**open and `never closed", "shown as it is");
  const deep = markdown("> ".repeat(100) + "deep")[0];
  assert.match(deep.textContent, /> > deep$/);
});

test("the_reader_shows_the_text_formatted_or_plain_and_remembers_it", async () => {
  const page = await open("work"), view = page.view("work");
  const ticketLine = () => view.querySelectorAll(".ticket").find(t => t.textContent.includes("A-1"));
  page.click(ticketLine()); await page.settle();
  const dialog = view.querySelector("dialog"), body = dialog.querySelector(".body"), plain = () => page.buttons(dialog, "Plain text")[0];
  assert.equal(plain().getAttribute("aria-pressed"), "false");
  assert.match(dialog.querySelector(".bar b").textContent, /^A-1 · Ticket A-1acme · api$/, "the repo, which a line on a phone leaves out");
  assert.equal(body.querySelectorAll(".md").length, 4);
  assert.equal(body.querySelectorAll("pre").length, 0);
  assert.equal(dialog.getAttribute("aria-label"), "A-1 · Ticket A-1", "the reader has a name");
  // an update of the page leaves the text alone, so the place in it stays
  const first = body.querySelector(".md");
  body.scrollTop = 120;
  await page.next(d => ({ ...d, now: d.now + 60 }));
  assert.equal(body.querySelector(".md"), first);
  assert.equal(body.scrollTop, 120);
  later(page);
  await press(page, dialog, "Plain text");
  assert.equal(plain().getAttribute("aria-pressed"), "true");
  assert.equal(body.querySelectorAll(".md").length, 0);
  assert.equal(body.querySelector("pre").textContent, "Status: fail · 81aa03f");
  assert.equal(localStorage.getItem("office.plain"), "1");
  await press(page, dialog, "Close");
  later(page);
  page.click(ticketLine()); await page.settle();
  assert.equal(body.parentNode, null);
  assert.equal(plain().getAttribute("aria-pressed"), "true", "remembered");
  assert.equal(dialog.querySelector(".body").querySelectorAll("pre").length, 4);
  later(page);
  await press(page, dialog, "Plain text");
  assert.equal(dialog.querySelector(".body").querySelectorAll(".md").length, 4);
});

test("a_line_says_no_program_no_address_no_commit_and_one_time", async () => {
  const page = await open("work"), view = page.view("work");
  assert.equal(line(page, "beta").textContent, "betaworking");
  page.click(line(page, "beta"));
  assert.match(panel(line(page, "beta")).querySelector("p").textContent, /claude.*terminal t2/);
  const failed = view.querySelectorAll(".ticket").find(t => t.textContent.includes("A-1"));
  assert.match(failed.textContent, /rounding error/);
  assert.doesNotMatch(failed.textContent + failed.title, /81aa03f| ago/);
  assert.equal(failed.querySelector("small").textContent, "2 min");
});

test("a_ticket_opens_on_the_report_that_decides_its_group", async () => {
  const page = await open("work"), view = page.view("work");
  page.click(view.querySelectorAll(".ticket").find(t => t.textContent.includes("A-1")));
  await page.settle();
  const body = view.querySelector("dialog .body");
  const named = text => text.split(/(?<=\.md)/)[0];
  const what = body.children.map(c => (c.tagName === "H3" ? named(c.textContent) : c.className === "report" ? "-" : c.tagName === "DETAILS"
    ? "folded " + named(c.querySelector("summary").textContent) : c.className));
  assert.deepEqual(what, ["reviewer.md", "-", "Tell a session about this ticket", "form", "reviewer-opus.md", "-", "builder.md", "-", "folded brief.md"]);
  assert.match(body.querySelector("h3 span").textContent, /^(today|yesterday|.+) \d\d:\d\d$/);
  assert.equal(body.querySelector("details").open, false);
  assert.doesNotMatch(body.querySelector("textarea").value, /81aa03f/);
  assert.match(body.querySelector("textarea").value, /Remy reported fail \(rounding error\)/);
  assert.match(body.textContent, /81aa03f/, "whole in the report");
});

test("history_has_spend_first_with_a_line_per_customer", async () => {
  const page = await open("work", { state: made(d => ({ ...d, cost: { ...d.cost, mainOnly: true }, night: { over: true, from: 0, to: 60, passed: [], failed: [], asked: 0, spend: 3 }, week: [] })) }), history = page.view("work").querySelector("details.history");
  history.open = true;
  history.listeners.toggle.forEach(f => f());
  const first = history.children.find(c => c.tagName === "DIV");
  assert.equal(first.querySelector("h3").textContent, "Spend");
  assert.match(first.textContent, /Main sessions only\./);
  assert.match(page.view("work").querySelector(".figures").textContent, /in 7 days · main sessions only/);
  assert.match(history.textContent, /at API prices, main sessions only.*Spend: main sessions only\./s, "also last night and the last 7 days");
  const rows = first.querySelectorAll(".kv").map(k => k.textContent);
  assert.deepEqual(rows.slice(0, 3), ["Acme$11.00 today · $50.00 in 7 days", "Globex$2.55 today · $11.20 in 7 days", "api$13.55 today · $61.20 in 7 days"]);
  assert.deepEqual(history.querySelectorAll("h3").map(x => x.textContent).filter(x => /today|report|Timeline/i.test(x)), ["Waiting on you, today", "Timeline"]);
});

test("history_shows_the_hours_of_each_customer_and_of_the_chosen_one_only", async () => {
  const row = (customer, min) => ({ customer, min, modelMin: 1, toolMin: min - 1, clockMin: 60, typed: 1, cost: 1234.4, unpriced: ["claude-x"], capped: 1, leftOut: 0, unsure: 0,
    about: customer ? [["Delivered", "2 merge requests merged, <i>1</i> ticket.", ""], ["Per ticket", "Average 1 h 54 min.", "From 11 min to 2 h."]] : [],
    stats: { tickets: customer ? 1 : 0 },
    agents: [{ role: "<b>builder</b>", tool: "Codex", min, runs: 2, input: 5, output: 1500, cacheRead: 2e6, cacheWrite: 0, cost: 3.5, unpriced: [] }],
    tickets: Array.from({ length: 12 }, (_, i) => ({ repo: "api", ticket: i ? "T-" + "ABCDEFGHIJKL"[i] : "", min, cost: 0, unpriced: ["claude-x"] })) });
  const beside = { ...row("globex", 0), customer: "globex", modelMin: 0, toolMin: 0, capped: 0, typed: 0, cost: 0, unpriced: [], agents: [], tickets: [], stats: { tickets: 0 } };      // merges, but no hours
  const record = { month: "2026-01", months: ["2026-01", "2025-12"], from: "2025-12-22", counted: NOW, pricesOf: "2027-01-01", first: false, running: false,
    partial: true, recorded: ["2026-01-01", "2026-01-12"], older: { days: 2, definitions: [1] }, problem: { kind: "stopped", at: NOW, who: ["globex"] }, customers: [row("acme", 78), row("", 30), beside],
    stats: { counted: NOW - 9000, problem: { at: NOW, why: "x" }, failed: [] } };
  for (const customer of ["", "acme"]) {
    const page = await open("work", { customer }), history = page.view("work").querySelector("details.history");
    const real = globalThis.fetch;
    globalThis.fetch = (url, opts) => (url.startsWith("/api/hours") ? (page.got.push(url), Promise.resolve({ ok: true, json: async () => record })) : real(url, opts));
    assert.deepEqual(page.got.filter(u => u.startsWith("/api/hours")), [], "nothing is read while History is closed");
    history.open = true;
    history.listeners.toggle.forEach(f => f());
    await page.settle();
    assert.deepEqual(page.got.filter(u => u.startsWith("/api/hours")), ["/api/hours?month=2026-01"]);
    const lines = history.querySelectorAll(".hrs summary").map(s => s.textContent);
    assert.deepEqual(lines.slice(0, 1), ["Acme1 h 18 min active$1,234 + no price for claude-x list price1 h clock1 message"]);
    assert.equal(lines.length, customer ? 1 : 3);
    if (!customer) assert.match(lines[1], /^No customer/);
    assert.match(history.textContent, /Waiting for you, for another agent or on a timer is left out/);
    const status = history.querySelector(".hours").querySelector('[role="status"]');
    assert.match(status.textContent, /^Counting stopped .*: the customer\.json of globex cannot be read\./);
    assert.equal(status.className, "err");
    assert.match(history.textContent, /Record from 22 December\. 2 days are counted by an earlier rule \(definition 1\)\./, "the day first, whatever the browser speaks");
    assert.match(history.textContent, /January 2026, up to 15 January 12:00\./, "the part of the month right above its figures");
    assert.equal(history.textContent.includes("1 h 48 min agent hours · 2 messages from you · $2,469 + no price for claude-x at list price"), !customer);
    const first = history.querySelector(".hrs");
    assert.deepEqual(first.querySelectorAll(".about p").map(x => x.textContent), ["Delivered: 2 merge requests merged, <i>1</i> ticket.",
      "Per ticket: Average 1\u00a0h\u00a054\u00a0min. From 11\u00a0min to 2\u00a0h."]);
    assert.deepEqual(first.querySelectorAll(".about .mid").map(x => x.textContent), ["From 11\u00a0min to 2\u00a0h."], "the figures stand out from what explains them");
    assert.equal(history.querySelectorAll(".about").length, customer ? 1 : 2, "nothing where there is nothing to say");
    if (!customer) assert.doesNotMatch(history.querySelectorAll(".hrs")[2].textContent, /thinking|Repo|Runs/, "no empty tables");
    const behind = history.querySelector(".hours").querySelectorAll(".err")[1];
    assert.equal(behind.textContent, "Delivered work, your own time and waits were last counted 15 January 09:30; the count of 15 January 12:00 failed. "
      + "What is newer is missing. The office tries again every hour.");
    URL.createObjectURL ||= () => "blob:x";
    await press(page, history, "Delivered tickets (CSV)");
    assert.equal(page.got.at(-1), "/api/tickets.csv?month=2026-01" + (customer ? "&customer=acme" : ""));
    assert.match(first.textContent, /<b>builder<\/b>1 h 18 min\$3\.5022\.0M2kCodex/, "as text, never as HTML");
    assert.deepEqual(first.querySelectorAll("th").map(x => x.textContent).filter(x => /cost|price/i.test(x)), ["List price", "List price"]);
    assert.equal(first.querySelectorAll("td.price").length, 1 + 10, "a cost and the models without a price may wrap");
    assert.match(first.textContent, /Active this month.*no ticket1 h 18 minno price for claude-xapi.*No ticket: work that could not be tied/);
    assert.doesNotMatch(first.textContent, /T-L/, "the ten largest first");
    await press(page, first, "Show all 12");
    assert.match(first.textContent, /T-L/);
  }
});

test("hours_that_are_not_there_yet_or_cannot_be_read_say_so_and_are_looked_for_again", async () => {
  const page = await open("work"), history = page.view("work").querySelector("details.history"), real = globalThis.fetch, wait = globalThis.setTimeout;
  let record = { month: "2026-01", months: [], first: true, running: true, problem: null, counted: null, customers: [] }, later = null;
  globalThis.fetch = (url, opts) => (url.startsWith("/api/hours") ? Promise.resolve({ ok: Boolean(record), json: async () => record }) : real(url, opts));
  globalThis.setTimeout = Object.assign((f, ms) => (ms === 4000 ? (later = f, 1) : wait(f, ms)), { real: wait.real });
  history.open = true;
  history.listeners.toggle.forEach(f => f());
  await page.settle();
  const section = history.querySelector(".hours"), save = page.buttons(section, "Hours per day (CSV)")[0], month = section.querySelector("select");
  assert.match(section.textContent, /First count going on/);
  assert.equal(save.disabled, true);
  assert.equal(page.buttons(section, "Delivered tickets (CSV)")[0].disabled, true);
  assert.equal(section.querySelector(".hrs"), null);
  record = { ...record, first: false, counted: NOW, months: ["2026-01", "2025-12"], partial: false };
  later(); await page.settle();
  assert.match(section.textContent, /Nothing recorded in January 2026\./);
  assert.match(section.textContent, /Delivered work, your own time and waits are not counted yet\./, "a record from before there was this");
  record = null;
  month.value = "2025-12"; month.onchange(); await page.settle();
  assert.match(section.textContent, /December 2025 could not be read\. Check that the office is running\./);
  assert.equal(month.options.length, 2, "the months stay");
  const idle = { customer: "acme", min: 5, modelMin: 5, toolMin: 0, clockMin: 5, typed: 0, cost: 1, unpriced: [], capped: 0, leftOut: 0, unsure: 0, about: [], agents: [], tickets: [], stats: { tickets: 0 } };
  record = { month: "2025-12", months: ["2026-01", "2025-12"], first: false, counted: NOW, problem: null, customers: [idle], partial: false, stats: { counted: NOW - 9000, problem: null, failed: [] } };
  month.onchange(); await page.settle();
  assert.equal(page.buttons(section, "Delivered tickets (CSV)")[0].disabled, true);
  assert.match(section.textContent, /No delivered tickets in December 2025\./);
  record = { ...record, customers: [{ ...idle, stats: { tickets: 0, merges: 21, tied: 0 } }] };
  month.onchange(); await page.settle();
  assert.match(section.textContent, /No merge request of December 2025 could be tied to a ticket\./);
  assert.match(section.textContent, /your own time and waits were last counted .* 09:30\. What is newer is missing\./, "over two hours old");
  const answers = globalThis.fetch;
  globalThis.fetch = url => (url.includes(".csv") ? Promise.resolve({ ok: false }) : answers(url));
  await press(page, section, "Hours per day (CSV)");
  assert.match(section.textContent, /The CSV of the hours per day could not be made\./);
  globalThis.fetch = answers;
  record = null;
  month.onchange(); await page.settle();
  record = { month: "2025-12", months: ["2026-01", "2025-12"], first: false, counted: NOW - 9000, problem: null, customers: [],
    partial: true, recorded: ["2025-12-22", "2025-12-31"] };
  await press(page, section, "Try again");
  assert.equal(document.activeElement, month, "the button goes away: the focus is on the month");
  assert.match(section.textContent, /Not counted since .*December 2025: only 22 to 31 December is recorded\..*Nothing recorded in December 2025\./);
  record = { month: "2026-01", months: [], first: true, running: false, counted: null, customers: [], problem: { kind: "failed", at: NOW } };
  month.value = "2026-01"; month.onchange(); await page.settle();
  const said = section.querySelector('[role="status"]').textContent;
  assert.equal(said, "The first count failed on 15 January at 12:00. There are no figures yet. The office tries again every hour.");
  globalThis.setTimeout = wait;
});

test("a_long_group_of_tickets_shows_the_rest_on_a_click", async () => {
  const many = Array.from({ length: 34 }, (_, i) => ticket("F-" + i, [report("reviewer.md", 100 + i, "fail", "x")]));
  const page = await open("work", { state: made(d => ({ ...d, workspaces: [{ ...d.workspaces[0], tickets: many }] })) }), view = page.view("work");
  const shown = () => view.querySelectorAll(".ticket").length;
  assert.equal(shown(), 30);
  const more = page.buttons(view, "Show 4 more")[0], says = () => [more.getAttribute("aria-expanded"), more.getAttribute("aria-label")];
  assert.deepEqual(says(), ["false", "Show 4 more: Failed or blocked"]);
  await press(page, view, "Show 4 more");
  assert.deepEqual(says(), ["true", "Show fewer: Failed or blocked"]);
  assert.equal(shown(), 34);
  shut(page, "Show more");
  later(page);
  await page.next();
  assert.equal(shown(), 34, "stays open at the next update");
  await press(page, view, "Show fewer");
  assert.equal(shown(), 30);
});

test("the_details_of_an_agent_show_what_runs_first", async () => {
  const page = await open("office");
  page.room.onSelect("Bo"); await page.settle();
  const who = page.view("office").querySelector(".who");
  assert.deepEqual(who.children.slice(1).map(c => c.textContent.split(" ")[0]), ["Working", "A-2", "Reports", "A-1"]);
});

test("the_room_says_what_is_wrong_and_rests_behind_another_view", async () => {
  let down = true;
  const createOffice = () => ({ update() {}, setFrontDesk() {}, setSelected() {}, resize() {}, dispose() {}, setVisible: v => seen.push(v) }), seen = [];
  const page = await open("office", { loadRoom: async () => { if (down) throw new Error("the office restarts"); return { createOffice }; } });
  const stage = page.view("office").querySelector(".stage");
  assert.match(stage.textContent, /could not be loaded/);
  down = false;
  await page.next();
  assert.equal(stage.textContent, "");
  page.ctx.open("work");
  assert.deepEqual(seen.slice(-1), [false]);
  location.hash = "#office"; page.ctx.open("office");
  assert.deepEqual(seen.slice(-1), [true]);

  const none = await open("office", { loadRoom: async () => ({ createOffice: () => { throw new Error("no context"); } }) });
  assert.match(none.view("office").querySelector(".stage").textContent, /WebGL/);
});

test("the_team_says_what_is_not_saved_and_folds_the_technical_fields", async () => {
  const page = await open("settings"), view = page.view("settings");
  const team = () => view.querySelectorAll(".agent");
  const advanced = team()[0].querySelector(".advanced");
  assert.equal(advanced.open, false);
  assert.deepEqual(advanced.querySelectorAll("[data-k]").map(x => x.dataset.k), ["file", "tool", "match", "robot"]);
  assert.ok(view.querySelectorAll("details.advanced").some(d => d.textContent.includes("Hook events")), "Hook events under Advanced");
  assert.doesNotMatch(view.textContent, /Default team(?!\?)/);
  assert.ok(page.buttons(view, "Reset to the default team").length);
  assert.ok(!view.querySelector(".unsaved").offsetParent, "nothing to save yet");

  await press(page, team()[1], "Remove");
  assert.equal(team().length, 1);
  shut(page, "Remove moves the next agent into place");
  later(page);
  assert.ok(view.querySelector(".unsaved").offsetParent);
  await press(page, view, "Undo changes");
  assert.equal(team().length, 2);
  assert.ok(!view.querySelector(".unsaved").offsetParent);
  later(page);
  await press(page, view, "Add an agent");
  assert.equal(team()[2].querySelector(".advanced").open, true, "a new agent needs a report file");
});

test("a_question_that_is_not_open_leaves_nothing_chosen", async () => {
  // beta stopped on a prompt, but its question was dismissed; alpha's is still open and on top of the list
  const state = made(d => ({ ...d, targets: d.targets.map(t => ({ ...t, status: t.address === "t2" ? "blocked" : t.status })),
    terminals: d.terminals.map(t => ({ ...t, status: t.address === "t2" ? "blocked" : t.status })) }));
  for (const phone of [false, true]) {
    const page = await open("work", { state, phone });
    page.click(line(page, "beta")); later(page);
    await press(page, page.view("work"), "Answer in Inbox");
    const inbox = page.view("inbox"), nothing = () => {
      assert.equal(page.shown(), "inbox");
      assert.equal(inbox.querySelectorAll(".row").filter(r => r.getAttribute("aria-current")).length, 0);
      assert.equal(inbox.querySelectorAll(".pick button").length, 0, "no choice to press");
      assert.ok(!inbox.classList.contains("open"));
    };
    nothing();
    assert.match(document.getElementById("toast").textContent, /answered or closed already/);
    await page.next();
    nothing();
    later(page);
    page.click(inbox.querySelector(".row"));      // a row you choose yourself opens as always
    assert.equal(inbox.querySelectorAll(".pick button").length > 0, true);
  }
});

test("a_new_session_starts_in_no_repo_you_did_not_choose", async () => {
  const page = await open("work"), view = page.view("work"), start = view.querySelector(".start");
  const repo = start.querySelector("select"), task = start.querySelector("textarea");
  assert.equal(repo.value, "");
  assert.equal(repo.options[0].textContent, "Choose a repo");
  task.value = "do the thing";
  await press(page, start, "Start session");
  assert.deepEqual(page.posted, []);
  assert.match(start.textContent, /Pick a repo first/);
  repo.value = WS; repo.onchange();
  await press(page, start, "Start session");
  assert.deepEqual(page.posted, [["/api/start", { ws: WS, task: "do the thing" }]]);
  assert.equal(localStorage.getItem("office.repo."), WS, "the next one starts there");
});

test("after_send_the_focus_is_back_on_send_and_esc_says_what_it_did", async () => {
  const page = await open("work");
  page.click(line(page, "beta"));
  const at = panel(line(page, "beta"));
  at.querySelector("textarea").value = "go on";
  const [send] = page.buttons(at, "Send");
  page.click(send);
  document.activeElement = document.body;      // a browser drops the focus of a button that goes off
  await page.settle();
  // the server compares what the page showed with the live session
  assert.deepEqual(page.posted, [["/api/message", { address: "t2", text: "go on", seen: { agent: "claude", cwd: WS, turn: 7 } }]]);
  assert.ok(document.activeElement === send, "the focus is not on Send");      // equal() would print the whole page
  later(page);
  await press(page, at, "Interrupt (Esc)");
  assert.match(at.textContent, /Esc pressed\./);
  // Esc answers a prompt, and only the Inbox knows which one you saw. A session in error still takes a message
  for (const [status, sends] of [["blocked", 0], ["error", 1]]) {
    await page.next(d => ({ ...d, terminals: d.terminals.map(t => (t.address === "t2" ? { ...t, status } : t)), targets: d.targets.map(t => (t.address === "t2" ? { ...t, status } : t)) }));
    assert.deepEqual(["Interrupt (Esc)", "Answer in Inbox", "Send"].map(b => page.buttons(at, b).length), [0, 1, sends], status);
  }
});

/* ---------- loading the page again ---------- */
const button = () => document.getElementById("reload");
const toast = () => document.getElementById("toast").textContent;
const reload = async page => { page.click(button()); await page.settle(); };
const asks = made(d => ({ ...d, build: "one", questions: { open: [question("q1", "t1", "alpha"),
  question("q2", "t2", "beta", { kind: "reply", options: [], mark: "", screen: "Shall I push?" })], history: [] } }));
const openBeta = page => page.click(page.view("inbox").querySelectorAll(".row").find(r => r.textContent.includes("beta")));
const type = (area, text) => { area.value = text; area.oninput?.({ target: area }); };

test("the_installed_app_has_a_reload_button_on_every_view", async () => {
  assert.equal((await open("inbox"), button().hidden), true, "a browser has its own");
  for (const installed of ["app", "iphone"]) {
    for (const view of ["inbox", "office", "work", "settings"]) {
      const page = await open(view, { installed, phone: true });
      assert.equal(button().hidden, false, view);
      page.click(button()); page.click(button());
      assert.equal(button().getAttribute("aria-busy"), "true", "it turns");
      await page.settle();
      assert.equal(page.reloads, 1, "once, also when it is pressed twice");
      assert.equal(page.location.hash.split("/")[0], "#" + view);
      assert.equal(button().getAttribute("aria-busy"), "true", "until the new page is there");
    }
  }
});

test("a_reload_keeps_the_half_typed_answer_and_holds_for_a_second", async () => {
  const page = await open("inbox", { installed: "app", state: asks });
  openBeta(page);
  type(page.view("inbox").querySelector("textarea"), "yes, but");
  await reload(page);
  assert.equal(page.reloads, 1);
  const next = await open(page.location.hash.slice(1), { installed: "app", state: asks, session: page.session });
  assert.equal(next.view("inbox").querySelector("h2[tabindex]").textContent, "May beta?", "at the same question");
  assert.equal(next.view("inbox").querySelector("textarea").value, "yes, but");
  // a tap that was on its way reaches nothing of the new page
  next.clock -= 5000;
  shut(next, "after a reload");
  const plain = await open("inbox", { state: asks });
  plain.clock -= 5000;
  assert.equal(plain.click(plain.view("inbox").querySelector(".row")), true, "a page that was simply opened does not wait");
});

test("a_reload_asks_first_when_something_typed_would_be_lost", async () => {
  const cases = [
    ["work", page => { page.click(line(page, "beta")); type(panel(line(page, "beta")).querySelector("textarea"), "go on"); }],
    ["work", page => type(page.view("work").querySelector(".start").querySelector("textarea"), "a new task")],
    ["work", async page => { page.click(page.view("work").querySelector(".ticket")); await page.settle(); type(page.view("work").querySelector("dialog").querySelector("textarea"), "about it"); }],
    ["settings", page => press(page, page.view("settings").querySelectorAll(".agent")[1], "Remove")],
  ];
  for (const [view, write] of cases) {
    const page = await open(view, { installed: "app" });
    const asked = [];
    globalThis.confirm = text => { asked.push(text); return false; };
    await write(page); later(page);
    await reload(page);
    assert.deepEqual([asked.length, page.reloads], [1, 0], view);
    assert.equal(button().getAttribute("aria-busy"), null, "it can be pressed again");
    globalThis.confirm = () => true;
    await reload(page);
    assert.equal(page.reloads, 1);
  }
});

test("an_office_that_cannot_be_reached_leaves_the_page", async () => {
  // it went away while the question was open, or while a click was being saved: the look comes after both
  const asked = await open("work", { installed: "app" });
  type(asked.view("work").querySelector(".start").querySelector("textarea"), "a new task");
  globalThis.confirm = () => (asked.down = true);
  await reload(asked);
  assert.equal(asked.reloads, 0);
  assert.match(toast(), /cannot be reached/);
  const saving = await open("inbox", { installed: "app" });
  let done; saving.slow = new Promise(r => { done = r; });
  const sent = saving.ctx.post("/api/mute", {});
  await reload(saving);
  done(); await sent; saving.down = true;
  await new Promise(r => setTimeout.real(r, 150)); await saving.settle();
  assert.equal(saving.reloads, 0);
  assert.match(toast(), /cannot be reached/);
  // what you type while it looks is asked about, or comes along
  const busy = await open("work", { installed: "app" }), look = globalThis.fetch;
  let asks = 0;
  globalThis.confirm = () => { asks++; return false; };
  globalThis.fetch = async (...of) => { if (of[0] === "/") type(busy.view("work").querySelector(".start").querySelector("textarea"), "a new task"); return look(...of); };
  await reload(busy);
  assert.deepEqual([asks, busy.reloads], [1, 0]);

  const page = await open("inbox", { installed: "app" });
  page.down = true;
  await reload(page);
  assert.equal(page.reloads, 0);
  assert.match(toast(), /cannot be reached/);
  assert.equal(button().getAttribute("aria-busy"), null);
  page.down = false;
  await reload(page);
  assert.equal(page.reloads, 1);
});

test("a_page_that_is_older_than_the_office_loads_itself_again", async () => {
  const newer = d => ({ ...d, build: "two" });
  const page = await open("inbox", { state: asks, build: "one" });
  await page.next();
  assert.equal(page.reloads, 0, "the same office");
  await page.next(newer);
  assert.equal(page.reloads, 1);
  // when that did not help it is not done over and over
  const still = await open("inbox", { state: newer(asks), build: "one", session: page.session });
  await still.next();
  assert.equal(still.reloads, 0);
  assert.match(document.getElementById("warn").textContent, /was updated. Reload this page/);

  // never over what you typed, wherever that is, nor while a click is being saved
  const writes = [
    ["inbox", page => { openBeta(page); const a = page.view("inbox").querySelector("textarea"); type(a, "yes, but"); return () => type(a, ""); }],
    ["inbox", page => { const box = page.view("inbox").querySelector(".find input"); box.focus(); return () => { document.activeElement = document.body; }; }],
    ["work", page => { page.click(line(page, "beta")); const a = panel(line(page, "beta")).querySelector("textarea"); type(a, "go on"); return () => type(a, ""); }],
    ["work", page => { const a = page.view("work").querySelector(".start").querySelector("textarea"); type(a, "a new task"); return () => type(a, ""); }],
    ["settings", async page => { await press(page, page.view("settings").querySelectorAll(".agent")[1], "Remove"); later(page); return () => press(page, page.view("settings"), "Undo changes"); }],
    ["inbox", page => { let done; page.slow = new Promise(r => { done = r; }); const sent = page.ctx.post("/api/mute", {}); return async () => { done(); await sent; }; }],
  ];
  for (const [view, write] of writes) {
    const at = await open(view, { state: asks, build: "one" });
    const clear = await write(at);
    await at.next(newer);
    await at.next();
    assert.equal(at.reloads, 0, `${view}: ${write}`);
    later(at);                                 // the line that says so came above the page: a second of rest
    await clear(); later(at);
    await at.next();
    assert.equal(at.reloads, 1, `${view}, cleared: ${write}`);
  }
});

test("coming_back_to_the_page_asks_for_the_state_at_once", async () => {
  const page = await open("inbox", { state: asks, build: "one" });
  await page.next();
  const states = () => page.got.filter(u => u === "/api/state").length, before = states();
  document.hidden = true; page.fire("visibilitychange");
  document.hidden = false; page.fire("visibilitychange");
  await page.settle();
  assert.equal(states(), before + 1);
});

test("an_address_with_a_question_opens_it_and_holds", async () => {
  const page = await open("inbox/q2", { state: asks, phone: true });
  page.clock -= 5000;
  const inbox = page.view("inbox");
  assert.equal(inbox.querySelector("h2[tabindex]").textContent, "May beta?");
  assert.ok(inbox.classList.contains("open"));
  assert.equal(page.location.hash, "#inbox");
  inbox.querySelectorAll(".do button").filter(b => b.textContent === "Dismiss").forEach(b => page.click(b));
  await page.settle();
  assert.deepEqual(page.posted, [], "its buttons were never seen");
  later(page);
  page.location.hash = "#inbox/q1"; page.fire("hashchange"); await page.settle();
  assert.equal(inbox.querySelector("h2[tabindex]").textContent, "May alpha?", "the page was open already");
  later(page);
  page.location.hash = "#inbox/q9"; page.fire("hashchange"); await page.settle();
  assert.match(toast(), /answered or closed already/);
});

test("markup_in_what_others_wrote_stays_text", async () => {
  const words = "Why does <img src=x onerror=alert(1)> show up?";
  const it = { id: 1, part: "waiting_on_you", summary: words, draft: words, link: "", source: "slack", author: "<b>Ben</b>", at: NOW, since: NOW, old: false, group: "" };
  const page = await open("inbox", { state: made(d => ({ ...d, questions: { open: [], history: [] } })),
    list: id => ({ ...emptyList(id), parts: { ...emptyList(id).parts, waiting_on_you: id === "acme" ? [it] : [] } }) });
  await page.next();
  const inbox = page.view("inbox");
  assert.deepEqual([inbox.querySelector(".row strong").textContent, inbox.querySelector(".row span").textContent], ["<b>Ben</b>", words]);
  assert.equal(inbox.querySelector("h2[tabindex]").textContent, words);
  // a failure to discuss it names it
  await press(page, inbox, "Discuss"); later(page);
  page.down = true;
  page.click(page.buttons(inbox, "Start")[0]);
  page.ctx.open("work"); await page.settle();
  assert.match(document.getElementById("warn").textContent, /<img src=x/);
  assert.equal([...inbox.querySelectorAll("img"), ...document.getElementById("warn").querySelectorAll("img")].length, 0);
});

/* ---------- Discuss ---------- */
const mail = (id, more) => ({ id, part: "waiting_on_you", summary: "Item " + id, draft: "", link: "", source: "slack", author: "Ann", at: NOW - id, since: NOW - id, old: false, group: "", ...more });
const API = { ...made().workspaces[0] }, WEB = { ...API, repo: "web", path: "/w/acme/web", tickets: [] }, PORTAL = { ...API, customer: "globex", repo: "portal", path: "/w/globex/portal", tickets: [] };
const people = items => id => ({ ...emptyList(id), parts: { ...emptyList(id).parts, waiting_on_you: id === "acme" ? items : [] } });
const calm = (change = x => x) => made(d => change({ ...d, questions: { open: [], history: [] }, workspaces: [API, WEB, PORTAL] }));
const itemPage = async (more = {}) => { const page = await open("inbox", { state: calm(), list: people([mail(1), mail(2)]), ...more }); await page.next(); later(page); return page; };
const ABOUT = { item: { customer: "acme", id: 1 } };
const box = page => page.view("inbox").querySelector(".discuss");
const talking = (about, address, change = x => x) => d => change({ ...d, discussions: [{ ...about, address, name: "discuss-item-1" }] });
const chosen = (page, text) => page.click(page.view("inbox").querySelectorAll(".row").find(r => r.textContent.includes(text)));

test("discuss_an_item_with_the_words_that_stand_there", async () => {
  const page = await itemPage(), inbox = page.view("inbox");
  assert.equal(box(page).hidden, true);
  const discuss = await press(page, inbox, "Discuss");
  assert.equal(document.activeElement.tagName, "SELECT", "no repo is chosen yet");
  shut(page, "the form opens");
  later(page);
  const repo = box(page).querySelector("select"), area = box(page).querySelector("textarea");
  assert.deepEqual([area.value, repo.options.map(o => o.textContent)], ["Let's discuss this.", ["Choose a repo", "api", "web"]], "only this customer's repos");
  await press(page, box(page), "Start");
  assert.deepEqual(page.posted, []);
  assert.match(box(page).textContent, /Pick a repo first/);
  assert.equal(box(page).querySelector(".err").scrolledTo, true, "on a phone it can be under the bar");
  later(page);
  repo.value = WEB.path; repo.onchange();
  // a slow start, pressed twice
  let done; page.slow = new Promise(r => { done = r; });
  const start = page.buttons(box(page), "Start")[0];
  page.click(start); page.click(start);
  assert.deepEqual([start.textContent, start.disabled], ["Starting…", true]);
  await page.next();
  assert.deepEqual([start.textContent, start.disabled], ["Starting…", true], "an update changes nothing");
  await page.next(talking(ABOUT, "t2"));       // the state can be faster than the answer
  assert.equal(page.buttons(page.view("inbox"), "Open discussion").length, 0);
  assert.equal(start.textContent, "Starting…");
  done(); await page.settle();
  assert.deepEqual(page.posted, [["/api/discuss", { ws: WEB.path, text: "Let's discuss this.", ...ABOUT }]]);
  assert.match(box(page).textContent, /Started\. The answer comes to your Inbox\./);
  await page.next(d => ({ ...d, discussions: [] }));       // a state from before the start that comes in late
  await page.next(talking(ABOUT, "t2"));
  assert.match(box(page).textContent, /Started\./);
  assert.equal(discuss.textContent, "Open discussion");
  assert.equal(repo.offsetParent, null, "the form is gone");
  later(page);
  // while it works: its session in Work
  page.click(discuss); await page.settle();
  assert.equal(page.shown(), "work");
  assert.equal(panel(line(page, "beta")).hidden, false);
  assert.equal(page.click(line(page, "alpha")), false, "the page holds");
  // the next item of this customer starts with the same repo
  assert.equal(localStorage.getItem("office.discuss.repo.acme"), WEB.path);
  later(page);
  page.ctx.open("inbox"); later(page);
  chosen(page, "Item 2");
  await press(page, inbox, "Discuss");
  assert.equal(box(page).querySelector("select").value, WEB.path);
  assert.equal(document.activeElement.tagName, "TEXTAREA");
});

test("open_discussion_leads_to_its_question", async () => {
  const asked = talking(ABOUT, "t2", d => ({ ...d, questions: { open: [question("q2", "t2", "beta", { kind: "reply", options: [], screen: "I read it.", title: "Waits for your reply" })], history: [] } }));
  for (const phone of [false, true]) {
    const page = await itemPage({ state: calm(asked), phone });
    page.click(page.view("inbox").querySelectorAll(".row").find(r => r.textContent.includes("Item 1") && !r.textContent.includes("Discussion"))); later(page);
    assert.match(box(page).textContent, /An answer waits for you\./);
    await press(page, page.view("inbox"), "Open discussion");
    assert.equal(page.shown(), "inbox");
    assert.match(page.view("inbox").querySelector(".meta").textContent, /^Ann, Acme · terminal t2/);
    shut(page, "Open discussion");
    // and back to what it is about
    later(page);
    await press(page, page.view("inbox").querySelector(".about"), "Item 1");
    assert.equal(page.view("inbox").querySelector("h2[tabindex]").textContent, "Item 1");
    assert.equal(page.buttons(page.view("inbox"), "Open discussion").length, 1);
    shut(page, "About");
  }
  const busy = await itemPage({ state: calm(talking(ABOUT, "t2")) });
  chosen(busy, "Item 1");
  assert.match(box(busy).textContent, /The agent is working\./);
  // in the ticket reader: it closes first, or nothing under it could be used
  const page = await open("work", { state: calm(talking({ ticket: { ws: WS, id: "A-1" } }, "t3")) }), dialog = page.view("work").querySelector("dialog");
  page.click(page.view("work").querySelectorAll(".ticket").find(t => t.textContent.includes("A-1")));
  await page.settle(); later(page);
  await press(page, dialog, "Open discussion");
  assert.equal(dialog.open, false);
  assert.equal(panel(line(page, "gamma")).hidden, false, "also when it was folded away as idle");
});

test("a_discussion_goes_by_what_it_is_about", async () => {
  const talks = [[ABOUT, "t2"], [{ item: { customer: "acme", id: 2 } }, "t3"], [{ ticket: { ws: WS, id: "A-1" } }, "t4"], [{ item: { customer: "acme", id: 99 } }, "t5"]];
  const long = Array.from({ length: 40 }, (_, i) => "line " + i).join("\n");
  const asked = d => ({ ...d, discussions: talks.map(([about, address]) => ({ ...about, address, name: "discuss-" + address })),
    questions: { history: [], open: ["t2", "t3", "t4", "t5", "t6"].map((t, n) => question("q" + t, t, "discuss-" + t, { kind: "reply", options: [], screen: long, title: "Waits for your reply", askedAt: NOW - 100 + n })) } });
  const page = await itemPage({ state: calm(asked) }), inbox = page.view("inbox");
  assert.deepEqual(inbox.querySelectorAll(".row").slice(0, 5).map(r => [r.querySelector("strong").textContent, r.querySelector("span").textContent]), [
    ["Ann", "Discussion: Item 1"], ["Ann", "Discussion: Item 2"], ["A-1", "Discussion: Ticket A-1"],
    ["discuss-t5", "Waits for your reply"], ["discuss-t6", "Waits for your reply"]]);
  // one that is stopped waits for your OK, not for a reply
  await page.next(d => ({ ...d, questions: { history: [], open: d.questions.open.map(q => (q.address === "t3" ? { ...q, kind: "blocked" } : q)) } }));
  assert.equal(inbox.querySelectorAll(".row")[1].querySelector("span").textContent, "Discussion, needs your OK: Item 2");
  await page.next(asked);
  chosen(page, "Discussion: Item 2");
  const read = inbox.querySelector(".read");
  assert.equal(read.querySelector(".about").textContent, "About: Item 2");
  assert.equal(read.querySelector(".screen").textContent, long, "the whole answer");
  assert.match(read.textContent, /Your reply(?!\. It is typed)/);
  await press(page, read, "Show less");
  assert.equal(read.querySelector(".screen").textContent.split("\n").length, 12);
  chosen(page, "discuss-t6");
  assert.equal(read.querySelector(".about").hidden, true);
  assert.equal(read.querySelector(".screen").textContent.split("\n").length, 12, "another session as before");
  assert.match(read.textContent, /typed into this terminal/);
  later(page);
  chosen(page, "Discussion: Ticket A-1"); later(page);
  await press(page, read.querySelector(".about"), "Ticket A-1");
  assert.equal(page.shown(), "work");
  assert.equal(page.view("work").querySelector("dialog").open, true);
});

test("trust_in_a_folder_is_not_given_here", async () => {
  const page = await open("inbox", { state: made(d => ({ ...d, canFocus: true, questions: { history: [], open: [question("q1", "t1", "alpha", { trust: true, options: [] })] } })) });
  const read = page.view("inbox").querySelector(".read");
  assert.match(read.textContent, /Claude asks once whether you trust this folder.*Answer that in Herdr on your Mac/);
  assert.equal(read.querySelector("textarea").offsetParent, null);
  assert.equal(read.querySelector(".pick").offsetParent, null);
  assert.equal(page.buttons(read, "Send answer").length, 0);
  assert.equal(page.buttons(read, "Show in Herdr").length, 1);
});

test("a_ticket_is_discussed_in_its_own_repo", async () => {
  const page = await open("work", { state: calm() }), dialog = page.view("work").querySelector("dialog");
  page.click(page.view("work").querySelectorAll(".ticket").find(t => t.textContent.includes("A-1")));
  await page.settle(); later(page);
  await press(page, dialog, "Discuss");
  later(page);
  const form = dialog.querySelector(".discuss");
  assert.equal(form.querySelector("select").offsetParent, null, "one repo is no choice");
  page.down = true;
  await press(page, form, "Start");
  assert.match(form.textContent, /Server not reachable/);
  page.down = false; later(page);
  await press(page, form, "Start");
  assert.deepEqual(page.posted, [["/api/discuss", { ws: WS, text: "Let's discuss this.", ticket: { ws: WS, id: "A-1" } }]]);
  assert.equal(localStorage.getItem("office.discuss.repo.acme"), null, "that was no choice");
  later(page);
  // a failure when he has left the reader
  page.down = true;
  await press(page, dialog, "Discuss"); later(page);
  page.click(page.buttons(form, "Start")[0]);
  dialog.close();
  await page.settle();
  assert.match(document.getElementById("warn").textContent, /The discussion of "A-1" was not started: Server not reachable/);
});

test("half_a_message_stays_and_holds_back_the_reload", async () => {
  const newer = d => ({ ...d, build: "two" }), page = await itemPage({ build: "one", state: calm(d => ({ ...d, build: "one" })) }), inbox = page.view("inbox");
  const area = () => box(page).querySelector("textarea");
  chosen(page, "Item 1");
  await press(page, inbox, "Discuss"); later(page);
  type(area(), "Is this about");
  await page.next();
  assert.equal(area().value, "Is this about");
  chosen(page, "Item 2");
  assert.equal(area().value, "Let's discuss this.");
  chosen(page, "Item 1");
  box(page).querySelector(".form").onkeydown({ key: "Escape", preventDefault() {}, stopPropagation() {} });
  assert.equal(area().offsetParent, null, "Esc closes the form");
  document.activeElement = document.body;
  await page.next(newer);
  assert.equal(page.reloads, 0, "what he typed is still there");
  later(page);
  await press(page, inbox, "Discuss"); later(page);
  assert.equal(area().value, "Is this about");
  await press(page, box(page), "Cancel"); later(page);
  await press(page, inbox, "Discuss"); later(page);
  assert.equal(area().value, "Let's discuss this.");
  document.activeElement = document.body;
  await page.next();
  assert.equal(page.reloads, 1, "the words that stood there are not his");
});

test("what_was_typed_for_an_item_that_closes_is_shown_once_more", async () => {
  let items = [mail(1)];
  const page = await itemPage({ list: id => people(items)(id) }), inbox = page.view("inbox");
  await press(page, inbox, "Discuss"); later(page);
  type(box(page).querySelector("textarea"), "Is this about");
  items = [];
  await page.next(); await page.next();
  assert.match(inbox.querySelector(".read").textContent, /No longer on the list.*Is this about/);
  assert.equal(page.ctx.discuss.typed(), true);
  later(page);
  await press(page, inbox, "Close");
  assert.equal(page.ctx.discuss.typed(), false);
});

test("no_discuss_without_a_program_or_a_repo", async () => {
  const none = async change => page_has(await itemPage({ state: calm(change) }));
  const page_has = page => page.buttons(page.view("inbox"), "Discuss").length;
  assert.equal(await none(d => d), 1);
  assert.equal(await none(d => ({ ...d, canStart: false })), 0);
  assert.equal(await none(d => ({ ...d, workspaces: [PORTAL] })), 0);
  const page = await open("work", { state: calm(d => ({ ...d, canStart: false })) });
  page.click(page.view("work").querySelector(".ticket")); await page.settle();
  assert.equal(page.buttons(page.view("work").querySelector("dialog"), "Discuss").length, 0);
});

/* ---------- the customer cards of Settings, and the Inbox of a customer without a source ---------- */
const source = (name, more) => ({ name, okAt: NOW - 3600, error: "", failedSince: null, incomplete: false,
  key: name === "boards" ? null : "there", keyName: name === "boards" ? null : `agent-office-acme-${name}`, ...more });
const CARDS = {
  acme: { name: "Acme", folders: ["/w/acme", "/srv/worktrees/acme"], level: "draft", run_at: "07:30", budget_usd: 0.5,
    sources: [source("boards"), source("jira", { error: "Jira refused the login (401)", failedSince: NOW - 90000 }),
      source("gitlab", { okAt: null, key: "missing" }), source("slack")], notSetUp: [] },
  globex: { name: "Globex <img>", folders: [], level: "read", run_at: "09:00", budget_usd: 2,
    sources: [source("boards"), source("gitlab", { okAt: null, key: "unknown", keyName: "agent-office-globex-gitlab" }),
      source("devcenter", { okAt: null, key: "missing", keyName: "agent-office-globex-devcenter" })], notSetUp: ["jira", "slack"] },
};
const cardOf = id => ({ customer: id, checkedAt: NOW - 3600, lastError: null, boardProblems: [], ...structuredClone(CARDS[id]) });
// the list says nothing about keys: only the settings do
const cardList = id => ({ ...emptyList(id), checkedAt: NOW - 3600, sources: CARDS[id].sources.map(({ key, keyName, ...s }) => s),
  channels: id === "acme" ? [{ id: "C1", name: "webshop", on: true }, { id: "C2", name: "<b>alerts</b>", on: false }] : [] });
const rooted = made(d => ({ ...d, root: "/w", brokenCustomers: [{ id: "acme-old", error: "customer.json of acme-old: name is missing" }] }));
const cards = (more = {}) => open("settings", { state: rooted, list: cardList, settings: cardOf, ...more });
const card = (page, n = 0) => page.view("settings").querySelectorAll(".card")[n];
const factOf = (page, label, n = 0) => card(page, n).querySelectorAll(".fact").find(f => f.querySelector("dt").textContent === label);
const said = (page, label, n = 0) => factOf(page, label, n).querySelector("dd").querySelectorAll("p").map(p => p.textContent).filter(Boolean);
const settingsReads = page => page.got.filter(u => u.startsWith("/api/followups/settings")).length;
const key = (node, name) => node.closest(".edit").onkeydown({ key: name, target: node, preventDefault() {} });

test("a_card_says_per_customer_what_is_set_up_and_whether_it_works", async () => {
  const page = await cards();
  assert.deepEqual(page.view("settings").querySelectorAll(".card h3").map(h => h.textContent), ["Acme", "Globex <img>", "acme-old"]);
  assert.match(card(page).querySelector(".top").textContent, /^Acmelast check .*\d\d:00$/);
  const folders = factOf(page, "Folders").querySelector("dd");
  assert.deepEqual(folders.children.map(f => [f.getAttribute("title"), f.children[0].textContent]),
    [["/w/acme", "acme"], ["/srv/worktrees/acme", "worktrees/acme"]]);
  assert.equal(folders.children[0].querySelector(".sr").textContent, "/w/acme");
  for (const [label, value] of [["Replies", "Drafts"], ["Daily check", "07:30 on weekdays"], ["Budget", "$0.50 per check"]]) {
    const shown = factOf(page, label).querySelector("dd").querySelector("span");
    assert.equal(shown.textContent, value);
    assert.equal(page.buttons(factOf(page, label), "Change")[0].getAttribute("aria-describedby"), shown.getAttribute("id"));
  }
  assert.equal(factOf(page, "Replies", 1).querySelector("dd").querySelector("span").textContent, "No drafts, list only");
  assert.match(said(page, "Jira").join(), /^failed since .*\d\d:00: Jira refused the login \(401\)$/);
  assert.deepEqual(said(page, "Boards"), ["Not compared: Jira failed."]);
  assert.deepEqual(said(page, "GitLab"), ["The key is missing in the Keychain: agent-office-acme-gitlab",
    "Add it as in the README under Setup."]);
  assert.deepEqual(said(page, "Slack"), ["working, 1 of 2 channels read"]);
  assert.equal(page.buttons(factOf(page, "Slack"), "Check again").length, 0);
  assert.equal(page.buttons(factOf(page, "GitLab"), "Check again")[0].getAttribute("aria-label"), "Check again for the GitLab key");
  assert.equal(factOf(page, "Not set up"), undefined);
  assert.deepEqual(said(page, "GitLab", 1), ["never read yet", "The Keychain could not be checked for agent-office-globex-gitlab."]);
  assert.deepEqual(said(page, "Dev Center", 1), ["Not signed in: agent-office-globex-devcenter is not in the Keychain", "Sign in as in the README under Dev Center."]);
  assert.deepEqual(said(page, "Boards", 1), ["Not compared: that needs Jira."]);
  assert.equal(factOf(page, "Not set up", 1).querySelector("dd").textContent, "Jira, Slack");
  assert.equal(factOf(page, "Folders", 1).querySelector("dd").textContent, "None listed");
  assert.equal(card(page, 2).textContent,
    "acme-oldThese settings cannot be used: customer.json of acme-old: name is missing. Correct it in customer.json.");

  // asked when Settings opens, not with every update
  assert.equal(settingsReads(page), 2);
  await page.next(); await page.next();
  assert.equal(settingsReads(page), 2);
  page.ctx.open("work"); page.ctx.open("settings"); await page.settle();
  assert.equal(settingsReads(page), 4);
  page.ctx.choose("globex");
  assert.deepEqual(page.view("settings").querySelectorAll(".card h3").map(h => h.textContent), ["Globex <img>"], "only the chosen one");

  // the key is there, but it is spent: that does not read as solved
  const spent = "Dev Center renewed the sign-in, but the office cannot save it in the Keychain. It needs a new sign-in: run python3 server.py sign-in globex devcenter";
  const other = await cards({ list: id => { const l = cardList(id); if (id === "globex") l.sources[2] = source("devcenter", { error: spent, failedSince: NOW - 60 }); return l; },
    settings: id => { const c = cardOf(id); if (id === "globex") c.sources[2].key = "there"; return c; } });
  assert.match(said(other, "Dev Center", 1).join(), /^failed since .*needs a new sign-in/);
  const unsaved = "cannot save agent-office-globex-devcenter in the Keychain";
  const stuck = await cards({ list: id => { const l = cardList(id); if (id === "globex") l.sources[2] = source("devcenter", { error: unsaved, failedSince: NOW - 60 }); return l; },
    settings: id => { const c = cardOf(id); if (id === "globex") c.sources[2].key = "there"; return c; } });
  assert.match(said(stuck, "Dev Center", 1)[0], /^failed since .*cannot save agent-office-globex-devcenter in the Keychain$/);
  assert.equal(said(stuck, "Dev Center", 1)[1], "Unlock the login keychain on the Mac of the office, then press Refresh in the Inbox.");
});

test("a_card_tells_which_board_cannot_be_read_and_what_to_do", async () => {
  const boardProblems = [{ path: "/w/globex/portal/.agent-work/board.md", error: "no table" }];
  const page = await cards({ settings: id => ({ ...cardOf(id), boardProblems }), list: id => ({ ...cardList(id), boardProblems }) });
  assert.deepEqual(said(page, "Boards", 1), ["Not compared: that needs Jira.", "1 board was not read.",
    "/w/globex/portal/.agent-work/board.md: no table.",
    "Where it differs from Jira is not in the list. Correct the file, then press Refresh in the Inbox."]);
});

test("a_change_of_a_setting_is_kept_until_it_is_saved_or_cancelled", async () => {
  const page = await cards({ installed: "app" });
  const open = async label => { later(page); await press(page, factOf(page, label), "Change"); return factOf(page, label).querySelector(".edit"); };
  let edit = await open("Budget");
  const input = edit.querySelector("input");
  assert.equal(input.value, "0.5");
  const hint = edit.querySelector("p");
  assert.equal(hint.textContent, "From $0.01 to $10.");
  assert.equal(input.getAttribute("aria-describedby"), hint.getAttribute("id"));
  assert.deepEqual(edit.querySelectorAll("button").map(b => b.getAttribute("aria-label")), ["Save Budget of Acme", "Cancel Budget of Acme"]);
  assert.ok(document.activeElement === input);
  input.value = "3";
  await page.next();                                // an update leaves it alone
  assert.ok(factOf(page, "Budget").querySelector(".edit") === edit && input.value === "3");
  const asked = [];
  globalThis.confirm = text => { asked.push(text); return false; };
  later(page); await reload(page);
  assert.deepEqual([asked.length, page.reloads], [1, 0], "it counts as typed");
  key(input, "Escape");
  assert.equal(factOf(page, "Budget").querySelector(".edit"), null);
  assert.ok(document.activeElement === page.buttons(factOf(page, "Budget"), "Change")[0], "the focus is back on Change");
  assert.deepEqual(page.posted, []);

  // a failure stays in the card with what was typed
  edit = await open("Daily check");
  assert.equal(edit.querySelector("p").textContent, "A day that had its check gets no second one.");
  edit.querySelector("input").value = "08:00";
  page.answer = { ok: false, error: "Disk full" };
  await press(page, edit, "Save");
  assert.deepEqual(page.posted, [["/api/followups/setting", { customer: "acme", run_at: "08:00" }]]);
  assert.deepEqual(said(page, "Daily check").slice(-1), ["Not saved: Disk full"]);
  assert.equal(edit.querySelector("input").value, "08:00");
  // and goes under the header when he has left
  let done;
  page.slow = new Promise(r => { done = r; });
  later(page); page.click(page.buttons(edit, "Save")[0]);
  page.ctx.open("work");
  done(); await page.settle();
  assert.match(document.getElementById("warn").textContent, /Acme: Daily check was not saved: Disk full/);

  page.ctx.open("settings"); await page.settle();
  page.slow = null; page.answer = { ok: true };
  edit = factOf(page, "Daily check").querySelector(".edit");
  const reads = settingsReads(page);
  later(page); await press(page, edit, "Save");
  assert.equal(factOf(page, "Daily check").querySelector(".edit"), null);
  assert.equal(settingsReads(page), reads + 1, "asked again after a change");
  assert.equal(page.view("settings").querySelector(".sr[role=\"status\"]").textContent, "Saved: Daily check of Acme, 08:00 on weekdays");
  edit = await open("Replies");
  edit.querySelector("select").value = "read";
  key(edit.querySelector("select"), "Enter"); await page.settle();
  assert.deepEqual(page.posted.at(-1), ["/api/followups/setting", { customer: "acme", level: "read" }]);
});

test("the_channel_switches_and_their_search_are_behind_show", async () => {
  const page = await cards(), slack = () => factOf(page, "Slack"), panel = () => slack().querySelector(".channels");
  const names = () => panel().querySelectorAll(".set").map(row => row.textContent);
  assert.equal(panel().hidden, true);
  await press(page, slack(), "Show");
  assert.equal(panel().hidden, false);
  assert.deepEqual(names(), ["<b>alerts</b>", "webshop"], "names are text");
  assert.deepEqual(panel().querySelectorAll("input[type=\"checkbox\"]").map(b => b.checked), [false, true]);
  const search = panel().querySelector("input[type=\"search\"]");
  type(search, "shop");
  assert.deepEqual(names(), ["webshop"]);
  type(search, "nothing");
  assert.match(panel().textContent, /No channel has that name\./);
  type(search, "");
  const box = panel().querySelector("input[type=\"checkbox\"]");
  page.answer = { ok: false, error: "Disk full" };
  box.checked = true; await box.onchange(); await page.settle();
  assert.deepEqual(page.posted, [["/api/followups/channel", { customer: "acme", channel: "C2", on: true }]]);
  assert.equal(box.checked, false);
  assert.match(panel().textContent, /Not saved: Disk full/);
  await press(page, slack(), "Hide");
  assert.equal(panel().hidden, true);
});

test("a_customer_without_a_source_is_not_called_all_clear", async () => {
  const quiet = made(d => ({ ...d, questions: { open: [], history: [] } }));
  const only = ids => id => ({ ...emptyList(id), sources: ids.includes(id) ? [source("boards")] : [source("boards"), source("jira")] });
  const page = await open("inbox", { state: quiet, list: only(["globex"]), customer: "globex", settings: cardOf });
  const inbox = () => page.view("inbox"), none = () => inbox().querySelector(".none").textContent;
  const checked = () => inbox().querySelector(".checked").textContent;
  assert.equal(none(), "Only your agentsNo source is connected for Globex.See Settings");
  assert.equal(inbox().querySelector(".none b").textContent, "Only your agents");
  assert.equal(checked(), "");
  later(page);
  await press(page, inbox(), "See Settings");
  assert.equal(page.shown(), "settings");
  assert.equal(document.activeElement.textContent, "Globex <img>", "the focus is on the customer's card");
  page.ctx.open("inbox");
  page.ctx.choose(""); await page.settle();
  assert.match(none(), /^All clear/);
  assert.match(checked(), /Acme/);
  assert.doesNotMatch(checked(), /Globex/);
  page.ctx.choose("acme"); await page.settle();
  assert.match(none(), /^All clear/);
  const nobody = await open("inbox", { state: quiet, list: only(["acme", "globex"]) });
  assert.equal(nobody.view("inbox").querySelector(".none b").textContent, "Only your agents");
  assert.match(nobody.view("inbox").querySelector(".none").textContent, /No source is connected for your customers\./);
  later(nobody);
  await press(nobody, nobody.view("inbox"), "See Settings");
  assert.equal(document.activeElement.textContent, "Customers", "under all customers the focus moves too");
});

test("a_card_can_be_asked_again_and_outlives_a_file_that_is_broken_for_a_moment", async () => {
  let missing = true, down = true;
  const settings = id => {
    if (down) return null;
    const got = cardOf(id);
    if (!missing) got.sources.forEach(s => { if (s.key === "missing") s.key = "there"; });
    return got;
  };
  const list = id => ({ ...cardList(id), lastError: { at: NOW - 100, text: "It stopped" },
    sources: [source("boards", { error: "cannot read the folder" }), ...cardList(id).sources.slice(1).filter(s => s.name !== "jira"),
      source("jira", { okAt: null })] });
  const page = await cards({ settings, list });
  assert.match(card(page).textContent, /The settings could not be read/);
  down = false; later(page);
  await press(page, card(page), "Try again");
  assert.ok(document.activeElement === card(page).querySelector("h3"), "the focus stays in the card");
  assert.match(card(page).querySelector(".top").textContent, /last finished check /);
  const stopped = card(page).querySelectorAll("p").find(p => p.textContent.startsWith("The last check stopped"));
  assert.equal(stopped.className, "err");
  assert.match(said(page, "Boards").join(), /cannot read the folder/, "an error of the boards shows without Jira's word too");
  missing = false; later(page);
  const reads = settingsReads(page);
  await press(page, factOf(page, "GitLab"), "Check again");
  assert.equal(settingsReads(page), reads + 1);
  assert.ok(!said(page, "GitLab").join().includes("missing"));
  assert.equal(page.buttons(factOf(page, "GitLab"), "Check again").length, 0);
  assert.ok(document.activeElement === card(page).querySelector("h3"));
  // the channel panel is a part of the list of facts
  assert.equal(factOf(page, "Slack").querySelector(".channels").tagName, "DD");

  later(page); await press(page, factOf(page, "Budget"), "Change");
  factOf(page, "Budget").querySelector("input").value = "4";
  const acme = rooted.customers[0];
  await page.next(d => ({ ...d, customers: d.customers.slice(1), brokenCustomers: [{ id: "acme", error: "half a file" }] }));
  await page.next(d => ({ ...d, customers: [acme, ...d.customers], brokenCustomers: [] }));
  assert.equal(factOf(page, "Budget").querySelector("input").value, "4");
});

test("a_missing_key_says_when_it_was_checked_again_and_when_it_is_there", async () => {
  let there = false;
  const failedOnIt = s => (s.name === "gitlab" ? { ...s, okAt: null, failedSince: NOW - 90000, error: "cannot read agent-office-acme-gitlab from the Keychain" } : s);
  const settings = id => ({ ...cardOf(id), sources: cardOf(id).sources.map(failedOnIt).map(s => (there && s.name === "gitlab" ? { ...s, key: "there" } : s)) });
  const list = id => ({ ...cardList(id), sources: cardList(id).sources.map(failedOnIt) });
  const page = await cards({ settings, list }), status = () => page.view("settings").querySelector(".sr[role=\"status\"]").textContent;
  assert.ok(!said(page, "GitLab").join().includes("Still missing"));
  later(page); await press(page, factOf(page, "GitLab"), "Check again");
  const still = said(page, "GitLab").find(x => x.startsWith("Still missing"));
  assert.match(still, /^Still missing, checked \d\d:\d\d\.$/);
  assert.equal(status(), still);
  there = true; later(page);
  await press(page, factOf(page, "GitLab"), "Check again");
  assert.deepEqual(said(page, "GitLab"), ["The key is there now. Refresh in the Inbox to read GitLab."]);
  assert.equal(factOf(page, "GitLab").querySelectorAll(".err").filter(x => x.textContent).length, 0, "nothing red");
  assert.equal(status(), "The key is there now. Refresh in the Inbox to read GitLab.");
});

/* ---------- a screen that folds ---------- */
const drafted = () => ({ list: people([mail(1, { draft: "Hi Ann" }), mail(2, { draft: "Hello" })]) });
const pane = page => { const el = page.view("inbox"); return [el.classList.contains("open"), !!el.querySelector(".list").inert]; };
const draftArea = page => page.view("inbox").querySelector(".read textarea");

test("folding_keeps_the_item_you_chose_or_typed_in_and_opens_no_other", async () => {
  const row = page => page.view("inbox").querySelectorAll(".row").find(r => r.textContent.includes("Item 2"));
  const cases = [
    ["only preselected", () => {}, false],
    ["chosen", page => chosen(page, "Item 2"), true],
    ["typed in", page => page.type(draftArea(page), "Hi Ann, soon"), true],
    ["with the focus", page => draftArea(page).focus(), true],
    ["chosen, then typing in the search", page => { chosen(page, "Item 2"); later(page); page.view("inbox").querySelector(".find input").focus(); }, false],
  ];
  for (const [what, does, stays] of cases) {
    const page = await itemPage(drafted());
    does(page); later(page);
    const had = document.activeElement, text = draftArea(page).value, inList = had === row(page);
    // by identity: assert.equal would print the whole fake page when it fails
    const focusStays = when => assert.ok(document.activeElement === had, `${what}${when}: the focus stays`);
    page.width(true);
    assert.deepEqual(pane(page), [stays, stays], what);
    assert.deepEqual(page.history.entries, [], what + ": a fold adds no entry, a tap does");
    assert.equal(draftArea(page).value, text, what);
    // a row goes behind the item, so its focus goes to the way back
    if (inList) assert.equal(document.activeElement.className, "back", what); else focusStays("");
    page.width(false);
    assert.deepEqual(pane(page), [false, false], what + ", unfolded");
    assert.equal(draftArea(page).value, text, what);
    if (inList) assert.ok(document.activeElement === row(page), what + ": back on the row"); else focusStays(", unfolded");
    page.width(true);
    assert.deepEqual(pane(page), [stays, stays], what + ", folded again");
    assert.deepEqual(page.history.entries, [], what + ": still none");
  }
});

test("a_field_the_browser_blurs_as_it_folds_gets_the_focus_back", async () => {
  const page = await itemPage(drafted()), area = draftArea(page);
  area.focus();
  page.width(true, area);
  assert.deepEqual(pane(page), [true, true]);
  assert.ok(document.activeElement === area);
});

test("the_list_keeps_its_top_row_when_the_rows_change_height", async () => {
  const page = await itemPage(drafted()), list = page.view("inbox").querySelector(".list");
  const [one, two] = list.querySelectorAll(".row");
  const scrolled = () => { for (const f of list.listeners.scroll) f({ type: "scroll" }); };
  one.top = -40; two.top = 10; list.scrollTop = 250; scrolled();
  two.top = 100;                                   // the rows above it grew
  page.width(true);
  assert.equal(list.scrollTop, 340);
  scrolled(); two.top = 10; page.width(false);
  assert.equal(list.scrollTop, 250);
  // another width on the same side of the line wraps the rows too; what the browser scrolls by itself then does not count
  globalThis.innerWidth = 951; page.fire("resize");
  two.top = 10; scrolled();
  globalThis.innerWidth = 1100; two.top = 70; scrolled(); page.fire("resize");
  assert.equal(list.scrollTop, 220);
});

const paneTitle = page => page.view("inbox").querySelector(".read h2");
const tapPane = page => page.click(paneTitle(page));

test("after_a_fold_the_next_tap_or_key_adds_the_entry_for_back_once", async () => {
  for (const gesture of [tapPane, page => page.key("a", draftArea(page))]) {
    const page = await itemPage(drafted());
    chosen(page, "Item 2"); later(page);
    for (let i = 0; i < 3; i++) { page.width(true); page.width(false); }
    page.width(true);
    assert.deepEqual(page.history.entries, [], "no pile, and none without a tap");
    gesture(page); gesture(page);
    assert.deepEqual(page.history.entries, ["(item)"]);
    page.width(false); page.width(true); gesture(page);
    assert.deepEqual(page.history.entries, ["(item)"], "the one that is there will do");
  }
});

test("back_after_folding_is_one_step_and_the_item_stays_closed", async () => {
  const cases = [
    ["the button before any tap", async page => { await press(page, page.view("inbox"), "‹ Inbox"); }, 0, 0],
    ["the button after a tap", async page => { tapPane(page); await press(page, page.view("inbox"), "‹ Inbox"); }, 1, 1],
    ["the browser before any tap", page => { page.history.state = null; page.fire("popstate"); }, 0, 0],
    ["the browser after a tap", page => { tapPane(page); page.history.state = null; page.fire("popstate"); }, 1, 0],
    ["Esc, which is no reason to add one", page => { page.key("Escape"); }, 0, 0],
  ];
  for (const [what, back, entries, backs] of cases) {
    const page = await itemPage(drafted());
    chosen(page, "Item 2"); later(page);
    page.width(true);
    await back(page); later(page);
    if (what.startsWith("Esc")) { assert.deepEqual(page.history.entries, [], what); continue; }
    assert.deepEqual(pane(page), [false, false], what);
    assert.deepEqual([page.history.entries.length, page.history.backs], [entries, backs], what);
    page.width(false); page.width(true);
    assert.deepEqual(pane(page), [false, false], what + ": he closed it");
  }
});

test("folding_behind_another_view_opens_the_item_when_you_come_back", async () => {
  const page = await itemPage(drafted());
  chosen(page, "Item 2"); later(page);
  page.ctx.open("work"); later(page);
  page.width(true);
  page.ctx.open("inbox"); later(page);
  assert.deepEqual(pane(page), [true, true]);
  assert.deepEqual(page.history.entries, ["#work", "#inbox"]);
  tapPane(page);
  assert.deepEqual(page.history.entries, ["#work", "#inbox", "(item)"]);
});

test("a_trip_by_the_bottom_bar_does_not_forget_what_you_chose_or_typed_in", async () => {
  for (const does of [page => chosen(page, "Item 2"), page => { chosen(page, "Item 2"); later(page); page.type(draftArea(page), "half a reply"); }]) {
    const page = await itemPage({ ...drafted(), phone: true });
    does(page); later(page);
    assert.deepEqual(pane(page), [true, true]);
    page.link("#work"); await page.settle(); later(page);
    page.width(false);
    page.link("#inbox"); await page.settle(); later(page);
    page.width(true);
    assert.deepEqual(pane(page), [true, true]);
  }
});

test("a_link_to_another_view_adds_no_entry_for_the_item", async () => {
  const page = await itemPage(drafted());
  chosen(page, "Item 2"); later(page);
  page.width(true);
  const link = document.createElement("a");
  document.body.append(link);
  page.click(link);
  assert.deepEqual(page.history.entries, []);
});

test("after_a_fold_the_field_with_the_focus_is_brought_into_view", async () => {
  const page = await itemPage({ ...drafted(), touch: true }), area = draftArea(page);
  Object.assign(globalThis, { innerWidth: 951 });
  area.focus();
  for (const [width, narrow] of [[382, true], [951, false]]) {
    area.scrolledTo = false;
    globalThis.innerWidth = width;
    page.width(narrow);
    assert.equal(area.scrolledTo, true, `at ${width}`);
  }
  // opened upright and closed are both narrow: no line is crossed, but the screen did fold
  globalThis.innerWidth = 669; page.width(true);
  area.scrolledTo = false;
  globalThis.innerWidth = 382; page.fire("resize");
  assert.equal(area.scrolledTo, true);
  area.scrolledTo = false;                          // only the height: a toolbar that slides away while you read
  page.fire("resize");
  assert.equal(area.scrolledTo, false);
});

test("the_parts_of_the_inbox_have_a_short_name_for_a_narrow_list", async () => {
  const page = await open("inbox");
  const parts = page.view("inbox").querySelectorAll("[data-part]");
  assert.deepEqual(parts.map(b => b.querySelector(".short").textContent), ["On you", "To do", "On others", "News"]);
  assert.deepEqual(parts.map(b => b.querySelector(".short").getAttribute("aria-hidden")), ["true", "true", "true", "true"]);
  assert.deepEqual(parts.map(b => b.getAttribute("aria-label").replace(/, .*/, "")), ["Waiting on you", "To do", "Waiting on others", "News"]);
});

test("on_a_touch_screen_the_line_that_explains_the_buttons_is_not_part_of_what_sticks", async () => {
  for (const touch of [false, true]) {
    const question = await open("inbox", { touch });
    const read = () => question.view("inbox").querySelector(".read");
    assert.equal(read().querySelectorAll(".do .why").length, touch ? 0 : 1);
    assert.match(read().querySelector(".why").textContent, /Dismiss takes it off the list/);
    const item = await itemPage({ touch, list: people([mail(1, { source: "jira" })]) });
    assert.equal(item.view("inbox").querySelectorAll(".do .why").length, touch ? 0 : 1);
    assert.equal(item.view("inbox").querySelectorAll(".why").length, 1);
    for (const [source, name] of [["jira", "Jira"], ["devcenter", "Dev Center"], ["slack", ""]]) {
      const why = (await itemPage({ touch, list: people([mail(1, { source })]) })).view("inbox").querySelector(".why");
      assert.deepEqual([why.textContent, why.hidden], name ? [`Only takes it off this list: nothing changes in ${name}.`, false] : ["", true]);
    }
  }
});

test("settings_shows_the_screen_in_a_table_that_follows_a_resize", async () => {
  Object.assign(globalThis, { innerWidth: 951, innerHeight: 585, devicePixelRatio: 3, screen: { width: 951, height: 669 },
    visualViewport: { height: 585, addEventListener() {} },
    getComputedStyle: () => ({ paddingTop: "0px", paddingRight: "47px", paddingBottom: "34px", paddingLeft: "47px" }) });
  const page = await open("settings", { installed: "iphone" });
  const rows = () => page.view("settings").querySelector(".screen-facts").querySelectorAll("tr").map(r => r.children.map(c => c.textContent));
  assert.deepEqual(rows(), [["Screen", "951 × 669"], ["Window", "951 × 585"], ["Visible height", "585"], ["Safe area top", "0"],
    ["Safe area right", "47"], ["Safe area bottom", "34"], ["Safe area left", "47"], ["Opened as", "Home Screen app"], ["Pixel ratio", "3"]]);
  Object.assign(globalThis, { innerWidth: 382, innerHeight: 580 });
  globalThis.visualViewport.height = 300.4;
  page.fire("resize");
  assert.deepEqual(rows().slice(1, 3), [["Window", "382 × 580"], ["Visible height", "300"]]);
  assert.deepEqual(page.posted, [], "nothing is sent");
});

/* ---------- notifications of the app ---------- */
const KEY = Buffer.from([4, ...Array(64).fill(7)]).toString("base64url"), KEY_BYTES = new Uint8Array([4, ...Array(64).fill(7)]).buffer;
const stands = more => () => ({ ok: true, key: KEY, missing: false, command: "python3 server.py install-push", error: "", this: null, others: [], removed: false, detail: true, ...more });
const mine = { id: "d1", name: "iPhone", added: NOW, lastSent: null, lastError: "" };
const SUB = { endpoint: "https://web.push.apple.com/old", key: KEY_BYTES };
const pushBox = page => page.view("settings").querySelector(".push");
const pushSays = page => pushBox(page).querySelector("p").textContent;
// the line that a screen reader reads out: it has to be there before the text comes
const told = (page, n = 0) => pushBox(page).querySelectorAll("p").filter(p => p.getAttribute("role") === "status" && p.offsetParent)[n].textContent;
const shownButtons = page => pushBox(page).querySelector(".do").querySelectorAll("button").filter(b => b.offsetParent).map(b => b.textContent);

test("settings_says_in_one_sentence_how_notifications_stand", async () => {
  const on = { this: mine }, there = () => fakeDevice({ permission: "granted", sub: SUB }), iphone = { installed: "iphone" };
  const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)";
  for (const [what, options, words, buttons] of [
    ["off", { ...iphone, device: fakeDevice(), push: stands() }, /^Off\. Turn it on/, ["Turn on"]],
    ["on", { ...iphone, device: there(), push: stands(on) }, /^On\. This device tells you/, ["Send a test", "Turn off"]],
    ["failed", { ...iphone, device: there(), push: stands({ this: { ...mine, lastError: "The push service refused it (error 403)." } }) },
      /did not arrive\. The push service refused it \(error 403\)\. Send a test to try again\.$/, ["Send a test", "Turn off"]],
    ["in Safari", { device: { ...fakeDevice(), PushManager: undefined }, push: stands() }, /only from the Home Screen\. In Safari, tap Share \(it can be behind the … button\)/, []],
    ["blocked", { ...iphone, device: fakeDevice({ permission: "denied" }), push: stands() }, /iPhone's Settings, under Notifications, Office/, ["Check again"]],
    ["blocked on a computer", { device: fakeDevice({ permission: "denied", ua: MAC }), push: stands() }, /in the browser's settings/, ["Check again"]],
    ["package missing", { ...iphone, device: fakeDevice(), push: stands({ key: "", missing: true }) }, /package is missing/, ["Check again"]],
    ["another browser", { push: stands() }, /cannot receive notifications/, []],
    ["file unreadable", { ...iphone, device: fakeDevice(), push: stands({ key: "", error: "data/push.json cannot be read." }) }, /cannot be read/, ["Check again"]],
    ["no answer", { ...iphone, device: fakeDevice(), push: () => ({ ok: false, error: "Server not reachable" }) }, /did not say how it stands/, ["Check again"]]]) {
    const page = await open("settings", options);
    assert.match(pushSays(page), words, what);
    assert.deepEqual(shownButtons(page), buttons, what);
    assert.equal(!!pushBox(page).querySelector("code").offsetParent, what === "package missing", what);
    assert.deepEqual((options.device?.log || []).filter(x => !x.startsWith("register")), [], `${what}: nothing is asked or changed by looking`);
    assert.deepEqual(page.posted, [], what);
  }
});

test("permission_is_asked_on_the_tap_and_turning_off_takes_it_all_back", async () => {
  const device = fakeDevice();
  let known = null;
  const page = await open("settings", { installed: "iphone", device, push: ({ endpoint }) => stands({ this: known === endpoint && endpoint ? mine : null })() });
  assert.deepEqual(device.log, [], "opening the app and Settings asks nothing");
  page.answer = { ok: true, id: "d1" };
  known = "https://web.push.apple.com/new1";
  await press(page, pushBox(page), "Turn on");
  assert.deepEqual(device.log, ["asked", "register /sw.js", "subscribe"]);
  assert.deepEqual(page.posted, [["/api/push/subscribe", { endpoint: known, keys: { p256dh: "p", auth: "a" }, name: "iPhone", was: "" }]]);
  assert.match(pushSays(page), /^On\./);
  const focus = () => document.activeElement.textContent;
  assert.deepEqual([focus(), told(page)], ["Send a test", "Turned on."]);
  const sending = press(page, pushBox(page), "Send a test");
  assert.deepEqual([told(page), document.activeElement.disabled], ["Sending…", false], "a button that goes off would drop the focus");
  await sending;
  assert.deepEqual(page.posted.at(-1), ["/api/push/test", { id: "d1" }]);
  assert.deepEqual([focus(), told(page)], ["Send a test", "Sent. It should show within a few seconds."]);
  await press(page, pushBox(page), "Turn off");
  assert.deepEqual(device.log.slice(3), ["unsubscribe", "unregister"]);
  assert.deepEqual(page.posted.at(-1), ["/api/push/remove", { id: "d1" }]);
  assert.match(pushSays(page), /^Off\./);
  assert.deepEqual([focus(), told(page)], ["Turn on", "Turned off."]);
  assert.equal(localStorage.getItem("office.push"), "");

  const refused = fakeDevice({ answer: "denied" }), other = await open("settings", { installed: "iphone", device: refused, push: stands() });
  const waits = pushBox(other).querySelectorAll("p").filter(p => p.getAttribute("role") === "status");
  assert.deepEqual(waits.map(p => [p.textContent, p.offsetParent !== null, p.className]), Array(3).fill(["", true, ""]), "there, and empty: .err:empty is not shown");
  await press(other, pushBox(other), "Turn on");
  assert.deepEqual([refused.log, other.posted], [["asked"], []]);
  assert.match(pushSays(other), /^Blocked/);
  assert.deepEqual([focus(), told(other)], ["Check again", "Not turned on: notifications are blocked."]);
  const back = async () => { other.fire("visibilitychange"); await other.settle(); };
  await back();
  assert.match(told(other), /^Not turned on/, "as long as nothing changed");
  refused.Notification.permission = "default";
  await back();
  assert.match(pushSays(other), /^Off\./);
  assert.equal(told(other), "", "it is no longer true");
});

test("what_was_put_right_elsewhere_shows_at_once_and_turns_nothing_on", async () => {
  const back = async page => { page.fire("visibilitychange"); await page.settle(); };
  const device = fakeDevice({ permission: "denied" });
  let answer = stands();
  const page = await open("settings", { installed: "iphone", device, push: () => answer() });
  assert.match(pushSays(page), /^Blocked/);
  device.Notification.permission = "default";
  await back(page);
  assert.match(pushSays(page), /^Off\./);
  answer = stands({ key: "", missing: true });
  await back(page);
  assert.match(pushSays(page), /package is missing/);
  await press(page, pushBox(page), "Check again");
  assert.match(told(page), /^Checked at \d\d:\d\d: nothing changed\.$/);
  assert.equal(document.activeElement.textContent, "Check again");
  answer = stands();
  await back(page);
  assert.deepEqual([pushSays(page).slice(0, 4), told(page)], ["Off.", ""], "nothing changed is no longer true");
  answer = stands({ key: "", missing: true });
  await back(page);
  device.Notification.permission = "denied";
  await press(page, pushBox(page), "Check again");
  assert.match(told(page), /^Checked at \d\d:\d\d\.$/, "from one problem to another is a change");
  device.Notification.permission = "default";
  answer = stands();
  await press(page, pushBox(page), "Check again");
  assert.match(pushSays(page), /^Off\./);
  assert.deepEqual([document.activeElement.textContent, told(page)], ["Turn on", "That is solved. You can turn them on here."]);
  answer = stands({ note: "The office uses version 1 of the package." });
  await back(page);
  assert.match(pushBox(page).textContent, /The office uses version 1 of the package\./);
  assert.deepEqual([device.log, page.posted], [[], []]);
});

test("a_test_that_fails_gives_its_reason_once", async () => {
  const why = "The push service refused it (error 403).";
  let last = "";
  const page = await open("settings", { installed: "iphone", device: fakeDevice({ permission: "granted", sub: SUB }), push: () => stands({ this: { ...mine, lastError: last } })() });
  page.answer = { ok: false, error: why }; last = why;
  await press(page, pushBox(page), "Send a test");
  assert.equal(pushBox(page).textContent.split(why).length, 2);
  assert.equal(told(page), "The test did not arrive.");
  page.answer = { ok: false, error: "Server not reachable" };
  await press(page, pushBox(page), "Send a test");
  assert.equal(told(page), "Server not reachable", "another reason is said");
});

test("a_device_that_was_on_is_registered_again_without_a_word_and_no_other", async () => {
  const again = ["unsubscribe", "subscribe"], other = new Uint8Array(65).buffer;
  for (const [what, id, options, answer, expected] of [
    ["the office lost it", "d1", { permission: "granted", sub: SUB }, {}, again],
    ["the browser lost it", "d1", { permission: "granted" }, {}, ["subscribe"]],
    ["the office has another key", "d1", { permission: "granted", sub: { ...SUB, key: other } }, { this: mine }, again],
    ["all is well", "d1", { permission: "granted", sub: SUB }, { this: mine }, []],
    ["never on here", "", { permission: "granted" }, {}, []],
    ["permission taken back", "d1", { permission: "denied" }, {}, []],
    ["permission not given yet", "d1", {}, {}, []],
    ["package gone", "d1", { permission: "granted", sub: SUB }, { key: "", missing: true }, []],
    ["removed on another device", "d1", { permission: "granted", sub: SUB }, { removed: true }, ["unsubscribe", "unregister"]]]) {
    const device = fakeDevice(options);
    const page = await open("inbox", { installed: "iphone", device, push: stands(answer), prefs: { push: id } });
    assert.deepEqual(device.log.filter(x => !x.startsWith("register")), expected, what);
    const told = expected.includes("subscribe");
    assert.deepEqual(page.posted.map(([path, body]) => [path, body.was]), told ? [["/api/push/subscribe", "d1"]] : [], what);
    if (what.startsWith("removed")) assert.equal(localStorage.getItem("office.push"), "", "it stays off");
  }
});

test("other_devices_have_a_remove_and_the_switch_says_when_it_was_not_saved", async () => {
  const phone = (id, more) => ({ id, name: "iPhone", added: NOW - 25 * 86400, lastSent: null, lastError: "", ...more }), added = NOW => new Date(NOW * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
  let others = [phone("d2", { lastSent: NOW - 7200, lastError: "The push service refused it (error 500)." }), phone("d3", { added: NOW })];
  const page = await open("settings", { installed: "iphone", device: fakeDevice(), push: () => stands({ others })() });
  const first = `added ${added(NOW - 25 * 86400)}, last sent 2 h ago`;
  assert.ok(pushBox(page).textContent.includes(`Other devicesiPhone${first}The push service refused it (error 500).Remove`), pushBox(page).textContent);
  assert.deepEqual(page.buttons(pushBox(page), "Remove").map(b => b.getAttribute("aria-label")), [`Remove iPhone, ${first}`, `Remove iPhone, added ${added(NOW)}, nothing sent yet`]);
  page.answer = { ok: false, error: "no" };
  await press(page, pushBox(page), "Remove");
  assert.deepEqual([told(page, 1), document.activeElement.getAttribute("aria-label")], ["iPhone was not removed: no", `Remove iPhone, ${first}`]);
  later(page);
  page.answer = { ok: true };
  const rest = others.slice(1);
  let button = page.buttons(pushBox(page), "Remove")[0];
  others = rest;
  page.click(button); await page.settle();
  assert.deepEqual(page.posted.at(-1), ["/api/push/remove", { id: "d2" }]);
  assert.equal(told(page, 1), "iPhone removed. It gets no notifications until you turn them on there again.");
  assert.match(document.activeElement.getAttribute("aria-label"), /nothing sent yet/, "to the next one");
  later(page);
  [button] = page.buttons(pushBox(page), "Remove");
  others = [];
  page.click(button); await page.settle();
  assert.equal(document.activeElement.textContent, "This device");
  assert.match(told(page, 1), /^iPhone removed/, "also after the last one");

  // one switch for all devices
  const box = pushBox(page).querySelector("input"), words = () => pushBox(page).textContent.split("All devices")[1];
  assert.equal(box.checked, true);
  assert.match(words(), /^Show the question in the notificationAlso on the lock screen, where others can read it\./);
  page.answer = { ok: false, error: "no" };
  box.checked = false; await box.onchange(); await page.settle();
  assert.deepEqual(page.posted.at(-1), ["/api/push/detail", { on: false }]);
  assert.equal(box.checked, true);
  assert.equal(told(page, 2), "Not saved: no");
  page.answer = { ok: true };
  box.checked = false; await box.onchange(); await page.settle();
  assert.deepEqual([box.checked, told(page, 2)], [false, "Saved."]);
  assert.match(words(), /Off: it only says that an agent is waiting for you\./);
});

test("notifications_stand_after_the_look_and_say_when_each_comes_twice", async () => {
  const twice = "With both on, you get each question twice.";
  for (const [enabled, more, expected] of [[true, { this: mine }, true], [true, { others: [mine] }, true], [true, {}, false], [false, { this: mine }, false]]) {
    const page = await open("settings", { state: made(d => ({ ...d, notify: { enabled, topic: "x" } })), installed: "iphone",
      device: fakeDevice({ permission: "granted", sub: SUB }), push: stands(more) });
    const settings = page.view("settings"), line = settings.querySelectorAll("p").find(p => p.textContent === twice);
    assert.equal(!!line?.offsetParent, expected);
    assert.deepEqual(settings.querySelectorAll("h2").slice(0, 2).map(x => x.textContent), ["Look", "Notifications"]);
  }
});

test("a_tap_on_a_notification_opens_the_question_and_keeps_what_is_half_typed", async () => {
  const reply = (id, address) => question(id, address, address, { kind: "reply", options: [], screen: "Which one?" });
  const state = made(d => ({ ...d, questions: { open: [reply("a1", "t1")], history: [] } }));
  const device = fakeDevice({ permission: "granted", sub: SUB });
  const page = await open("inbox", { state, installed: "iphone", device, push: stands({ this: mine }), prefs: { push: "d1" }, phone: true });
  page.ctx.open("inbox", "a1"); await page.settle(); later(page);
  const area = () => page.view("inbox").querySelector("article").querySelector("textarea");
  page.type(area(), "half an ans");
  page.ctx.open("work"); later(page);

  // the question is newer than what this page has: it looks first, and does not say that it is closed
  const asked = page.view("inbox").querySelector("h2[tabindex]").textContent;
  const served = { ...state, questions: { open: [reply("a1", "t1"), reply("b2", "t2")], history: [] } };
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts) => (url.startsWith("/api/state") ? { ok: true, json: async () => structuredClone(served) } : real(url, opts));
  device.tell({ navigate: "#inbox/b2" }); await page.settle();
  assert.equal(page.shown(), "inbox");
  assert.equal(page.view("inbox").querySelector("h2[tabindex]").textContent, "May t2?");
  assert.notEqual(asked, "May t2?");
  assert.equal(page.reloads, 0);
  assert.doesNotMatch(document.getElementById("toast").textContent, /closed/, "it was never called closed");
  later(page);
  page.ctx.open("inbox", "a1"); await page.settle();
  assert.equal(area().value, "half an ans");

  later(page);
  device.tell({ navigate: "#inbox/c3" }); await page.settle();
  assert.match(document.getElementById("toast").textContent, /answered or closed already/);
  // nothing else in a message moves the page
  page.ctx.open("work");
  for (const odd of [{ navigate: "#settings" }, { navigate: "https://evil.example/#inbox" }, { navigate: 5 }, null, {}]) device.tell(odd);
  assert.equal(page.shown(), "work");
});

test("the_icon_has_the_number_that_the_page_shows", async () => {
  const device = fakeDevice(), set = [];
  Object.assign(device.navigator, { setAppBadge: async n => { set.push(n); }, clearAppBadge: async () => { set.push(0); } });
  const page = await open("office", { device });
  assert.deepEqual([set.at(-1), page.ids.badge.textContent], [1, "1"]);
  await page.next(d => ({ ...d, questions: { open: [], history: [] } }));
  assert.deepEqual([set.at(-1), page.ids.badge.textContent], [0, ""]);
  // of all customers, whatever is chosen, and also when one list is not complete
  const failed = id => ({ ...emptyList(id), sources: [{ name: "slack", okAt: null, error: "refused" }] });
  const chosen = await open("office", { device, customer: "globex", list: failed });
  assert.deepEqual([set.at(-1), chosen.ids.badge.textContent], [1, "?"]);
  await chosen.next(d => ({ ...d, questions: { open: [], history: [] } }));
  assert.equal(set.at(-1), 0);
  // while the lists are still being read there is no number to set
  const none = [], slow = fakeDevice();
  Object.assign(slow.navigator, { setAppBadge: async n => { none.push(n); }, clearAppBadge: async () => { none.push(0); } });
  await open("office", { device: slow, list: () => new Promise(() => {}) });
  assert.deepEqual(none, [], "a number that is still being counted never clears the icon");
});

// sw.js as a browser runs it. pages: the windows of the office that are open.
function worker({ pages = [], badge = true } = {}) {
  const on = {}, did = [];
  const self = { addEventListener: (type, f) => { on[type] = f; }, skipWaiting() {}, location: { origin: "https://office.example" },
    registration: { showNotification: async (title, options) => { did.push(["show", title, options]); } },
    clients: { claim: async () => {}, matchAll: async () => pages, openWindow: async url => { did.push(["open", url]); } },
    navigator: badge ? { setAppBadge: async n => { did.push(["badge", n]); }, clearAppBadge: async () => { did.push(["badge", 0]); } } : {} };
  vm.runInNewContext(readFileSync(new URL("../sw.js", import.meta.url), "utf8"), { self, URL, Promise, Number });
  const fire = async (type, event) => { let done; on[type]({ ...event, waitUntil: p => { done = p; } }); await done; return did; };
  return { on, fire, push: text => fire("push", { data: text === undefined ? null : { json: () => JSON.parse(text) } }),
    tap: navigate => fire("notificationclick", { notification: { close() { did.push(["close"]); }, data: { navigate } } }) };
}
const SENT = JSON.stringify({ web_push: 8030, app_badge: "3", notification: { title: "alpha stopped on a prompt", body: "Proceed?", tag: "q1",
  navigate: "https://office.example/#inbox/a1", app_badge: "3" } });

test("the_worker_shows_what_came_and_stands_between_nothing", async () => {
  const w = worker();
  assert.deepEqual(Object.keys(w.on).sort(), ["activate", "install", "notificationclick", "push"], "no fetch handler");
  assert.doesNotMatch(readFileSync(new URL("../sw.js", import.meta.url), "utf8"), /caches/);
  const [show, badge] = await w.push(SENT);
  assert.deepEqual([show[1], show[2].body, show[2].tag, show[2].data.navigate, badge], ["alpha stopped on a prompt", "Proceed?", "q1", "https://office.example/#inbox/a1", ["badge", 3]]);
  assert.deepEqual((await worker().push(SENT.replaceAll('"3"', '"0"'))).at(-1), ["badge", 0]);
  for (const odd of [undefined, "not json", "null", "[]"]) assert.deepEqual((await worker({ badge: false }).push(odd)).map(d => d.slice(0, 2)), [["show", "Agent office"]], String(odd));
});

test("a_tap_goes_to_the_open_app_and_else_opens_it", async () => {
  const at = "https://office.example/#inbox/a1", got = [];
  const page = (url, more) => ({ url, postMessage: m => got.push([url, m.navigate]), focus: async () => got.push([url, "focus"]), ...more });
  const away = page("https://office.example/icons/icon-192.png"), app = page("https://office.example/#work"), front = page("https://office.example/#inbox", { visibilityState: "visible" });
  assert.deepEqual(await worker({ pages: [away, app, front] }).tap(at), [["close"]]);
  assert.deepEqual(got, [[front.url, "#inbox/a1"], [front.url, "focus"]]);
  assert.deepEqual(await worker({ pages: [away] }).tap(at), [["close"], ["open", at]]);
  assert.deepEqual(await worker().tap("https://evil.example/"), [["close"]]);
  assert.deepEqual(await worker().tap("http://[x"), [["close"], ["open", "https://office.example/#inbox"]], "one that cannot be read");
  const stuck = page("https://office.example/", { focus: async () => { throw new Error("no"); } });
  assert.deepEqual(await worker({ pages: [stuck] }).tap(at), [["close"]], "also when the browser does not bring it to the front");
});

/* ---------- the rows of the inbox, and the reply within reach ---------- */
test("a_row_names_the_source_for_your_own_message_and_the_customer_only_under_all", async () => {
  const page = await itemPage({ list: people([mail(1, { byMe: true }), mail(2)]) });
  const cells = () => page.view("inbox").querySelectorAll(".row").map(r => [r.querySelector("strong").textContent, r.querySelector("em").hidden ? "" : r.querySelector("em").textContent]);
  assert.deepEqual(cells(), [["Slack", "Acme"], ["Ann", "Acme"]]);
  page.ctx.choose("acme"); await page.settle();
  assert.deepEqual(cells(), [["Slack", ""], ["Ann", ""]]);
});

test("the_pane_says_that_a_finished_turn_waits_for_a_reply_and_drops_what_the_terminal_drew_over_it", async () => {
  const screen = "I pushed it.      Jump to bottom (click) ↓   and more\n※ recap: The cart is fixed. Next is the\n  mail. (disable recaps in /config)\nShall I merge it?";
  const asked = question("q2", "t2", "beta", { kind: "reply", options: [], title: "Shall I merge it?", screen });
  const page = await open("inbox", { state: calm(d => ({ ...d, questions: { open: [asked], history: [] } })) });
  const read = () => page.view("inbox").querySelector(".read");
  assert.match(read().querySelector(".meta").textContent, /waits for your reply/);
  assert.equal(read().querySelector(".screen").textContent, "I pushed it. and more\nShall I merge it?");
  await page.next(d => ({ ...d, questions: { open: [{ ...asked, ask: false }], history: [] } }));
  page.click(page.buttons(page.view("inbox"), "Show")[0]);
  page.click(page.view("inbox").querySelector(".row")); await page.settle();
  assert.match(read().querySelector(".meta").textContent, /finished/);
  assert.doesNotMatch(read().querySelector(".meta").textContent, /reply/);
});

// A pane of 700 high with a screen text of 400. `send` is where the Send button ends with all of the text and no
// "Show all" under it; the choices of a stopped prompt end 70 higher. Both move as the page changes those two.
const measured = async (page, send) => {
  const read = page.view("inbox").querySelector(".read");
  read.clientHeight = 700;
  const pre = read.querySelector(".screen"), button = read.querySelectorAll(".do button").find(b => !b.hidden), pick = read.querySelector(".pick");
  const shown = () => parseFloat(pre.style.maxHeight) || 400;
  const ends = (node, whole) => {
    node.getBoundingClientRect = () => {
      const bottom = whole - (pre ? 400 - shown() : 0) + (pre && !pre.parentNode.querySelector("button").hidden ? 48 : 0);
      return { top: bottom - 44, bottom, height: 44 };
    };
  };
  if (pre) pre.getBoundingClientRect = () => ({ top: 0, bottom: shown(), height: shown() });
  ends(button, send);
  if (pick) ends(pick, send - 70);
  page.fire("resize"); await page.settle();
  return { read, pre, replies: () => page.buttons(read, "Reply"), answers: () => page.buttons(read, "Answer") };
};
// a browser takes the focus from what is hidden
const blursWhenHidden = node => {
  let off = node.hidden;
  Object.defineProperty(node, "hidden", { get: () => off, set: v => { off = v; if (v && document.activeElement === node) document.activeElement = document.body; } });
};
const longScreen = Array.from({ length: 30 }, (_, n) => "line " + n).join("\n");
const replying = more => calm(d => ({ ...d, questions: { open: [question("q2", "t2", "beta", { kind: "reply", options: [], title: "Merge?", screen: longScreen, ...more })], history: [] } }));

test("on_a_phone_the_screen_text_gives_way_so_that_the_reply_field_and_send_show", async () => {
  const page = await open("inbox", { state: replying(), phone: true, touch: true });
  page.click(page.view("inbox").querySelector(".row")); await page.settle(); later(page);
  const { read, pre, replies } = await measured(page, 900);
  assert.equal(pre.style.maxHeight, "144px", "with the \"Show all\" below it counted in");
  assert.ok(pre.classList.contains("cut"));
  assert.equal(replies().length, 0);
  assert.match(read.textContent, /Show all 30 lines/);
  await press(page, read, "Show all 30 lines");
  assert.equal(pre.style.maxHeight, "");
  assert.equal(replies().length, 1, "all of it: the field is out of sight");
});

test("where_field_and_send_cannot_fit_Reply_goes_to_the_field", async () => {
  for (const narrow of [true, false]) {
    const page = await open("inbox", { state: replying(), phone: narrow, touch: true });
    page.click(page.view("inbox").querySelector(".row")); await page.settle(); later(page);
    const { read, pre, replies } = await measured(page, 1200);
    assert.equal(pre.style.maxHeight, "", "too little room to shorten the text");
    const [reply] = replies(), area = read.querySelector("textarea");
    assert.ok(reply.parentNode === read.querySelector(narrow ? ".top" : ".titled"), narrow ? "beside ‹ Inbox" : "beside the title");
    assert.ok(read.querySelector("article").classList.contains("loose"), "nothing sticks over the field");
    blursWhenHidden(reply);
    reply.focus();
    await page.next();
    assert.ok(document.activeElement === reply, "a refresh leaves the focus on it");
    await press(page, read, "Reply");
    assert.ok(document.activeElement === area);
    assert.equal(area.closest("label").scrolledTo, true);
    assert.equal((await measured(page, 600)).replies().length, 1, "while you type nothing moves");
    document.activeElement = document.body;
    const fits = await measured(page, 600);
    assert.equal(fits.replies().length, 0);
    assert.ok(!read.querySelector("article").classList.contains("loose"));
  }
});

test("a_short_screen_text_counts_Show_all_too_and_keeps_it_while_you_type", async () => {
  const screen = Array.from({ length: 8 }, (_, n) => "line " + n).join("\n");
  const page = await open("inbox", { state: replying({ screen }), phone: true, touch: true });
  page.click(page.view("inbox").querySelector(".row")); await page.settle(); later(page);
  const { read, pre } = await measured(page, 800);
  assert.equal(pre.style.maxHeight, "244px");
  read.querySelector("textarea").focus();
  await page.next();
  assert.equal(page.buttons(read, "Show all 8 lines").length, 1);
});

// A stopped prompt in a pane of 700 high: what stands above the screen text is `above` high, a line of it 20, the line
// that says more stood above it 20, "Show all" 48, the first choice ends 44 below those, all of them 150, the other
// buttons 70 further.
const shown = pre => pre.children.filter(part => !part.hidden).map(part => part.textContent).join("").replace(/\n$/, "");
const stopped = async (screen, above, options = CHOICES) => {
  const page = await open("inbox", { touch: true, phone: true, state: calm(d => ({ ...d, questions: { open: [question("q1", "t1", "alpha", { screen: screen.join("\n"), options })], history: [] } })) });
  page.click(page.view("inbox").querySelector(".row")); await page.settle(); later(page);
  const read = page.view("inbox").querySelector(".read"), pre = read.querySelector(".screen"), pick = read.querySelector(".pick");
  read.clientHeight = 700;
  const text = () => 20 * shown(pre).split("\n").length + (pre.classList.contains("partial") ? 20 : 0);
  const ends = (node, more) => {
    node.getBoundingClientRect = () => {
      const bottom = above + text() + (pre.parentNode.querySelector("button").hidden ? 0 : 48) + more;
      return { top: bottom - 44, bottom, height: 44 };
    };
  };
  ends(pick, 150);
  ends(pick.querySelector("button"), 44);
  for (const button of read.querySelectorAll(".do button")) ends(button, 220);
  page.fire("resize"); await page.settle();
  return { page, read, pre, text: () => shown(pre), partial: () => pre.classList.contains("partial"), answers: () => page.buttons(read, "Answer"),
    all: () => page.buttons(read, /^Show (all|less)/).map(b => b.textContent) };
};
const RULE = "─".repeat(60), ASKED = [" Do you want to proceed?"];
const CHOICES = [["1", "Yes"], ["2", "Yes, and don't ask again"], ["3", "No"]].map(([key, label]) => ({ key, label }));
const MENU = [" ❯ 1. Yes", "   2. Yes, and don't ask again", "   3. No", "", " Esc to cancel · Tab to amend"];
const BASH = [" Bash command", "", "   kubectl rollout restart deploy/api --namespace staging", "   Restart the api in staging", ""];
const PROMPT = [...BASH, ...ASKED].join("\n");

test("a_stopped_prompt_shows_its_command_with_the_choices_or_says_Answer", async () => {
  const screen = [RULE, ...BASH, ...ASKED, ...MENU];
  let got = await stopped(screen, 200);
  assert.deepEqual([got.text(), got.all(), got.answers().length], [screen.join("\n"), [], 0], "where there is room nothing changes");
  got = await stopped(screen, 330);
  assert.equal(got.text(), [RULE, PROMPT].join("\n"), "the choices are buttons below, so they go first");
  assert.deepEqual([got.all(), got.answers().length, got.partial()], [["Show all 12 lines"], 0, false]);
  await press(got.page, got.read, "Show all 12 lines");
  assert.equal(got.text(), screen.join("\n"), "all of it, the choices too");
  assert.deepEqual(got.all(), ["Show less"]);

  got = await stopped(["● I will restart it.", "", ...screen], 340);
  assert.equal(got.text(), PROMPT, "then what stands above the prompt");
  assert.deepEqual([got.partial(), got.answers().length], [true, 0], "and it shows that something does");

  got = await stopped(["● I will restart it.", "", ...screen], 420);
  assert.deepEqual([got.text(), got.answers().length], [PROMPT, 0], "the command with the first choice at the least");

  got = await stopped(["● I will restart it.", "", ...screen], 500);
  assert.equal(got.text(), ["● I will restart it.", "", ...screen].join("\n"), "the command does not fit with the choices: nothing is left out");
  assert.deepEqual([got.all(), got.partial()], [[], false]);
  const [answer] = got.answers();
  blursWhenHidden(answer);
  answer.focus();
  await got.page.next();
  assert.ok(document.activeElement === answer, "a refresh leaves the focus on it");
  await press(got.page, got.read, "Answer");
  const pick = got.read.querySelector(".pick");
  assert.equal(pick.scrolledTo, true);
  assert.ok(document.activeElement === pick, "not on a choice: a second Enter would press it");

  // longer than the lines that show until you ask for more: the prompt is whole all the same
  const long = [RULE, " Bash command", "", ...Array.from({ length: 20 }, (_, n) => "   echo " + n), "", ...ASKED, ...MENU];
  got = await stopped(long, 0);
  assert.equal(got.text(), long.slice(1, 25).join("\n"));
});

test("what_cannot_be_told_apart_in_a_prompt_stays_in_the_text", async () => {
  // where the prompt starts cannot be told: nothing is left out, however long it is
  for (const head of [[], Array.from({ length: 20 }, (_, n) => "   echo " + n)]) {
    const screen = [...head, ...BASH, ...ASKED, ...MENU], got = await stopped(screen, 500);
    assert.deepEqual([got.text(), got.all(), got.answers().length], [screen.join("\n"), [], 1]);
  }
  // nothing stands between what a prompt could start with and its choices
  for (const screen of [MENU, [RULE, ...MENU]]) {
    const got = await stopped(screen, 500);
    assert.deepEqual([got.text(), got.all()], [screen.join("\n"), []]);
  }
  // plain keys, and a choice that its button does not carry in full: wrapped, explained or cut
  const wrapped = [MENU[0], MENU[1], "      for kubectl in /w/shop", ...MENU.slice(2)];
  const cut = "Yes, and don't ask again for commands that start with `kubectl` (p)";
  for (const [menu, options] of [[MENU, []], [wrapped, CHOICES], [[MENU[0], "   2. " + cut, ...MENU.slice(2)], [CHOICES[0], { key: "2", label: cut.slice(0, 60) }, CHOICES[2]]]]) {
    const got = await stopped(["● I will restart it.", "", RULE, ...BASH, ...ASKED, ...menu], 250, options);
    assert.ok(got.text().endsWith([PROMPT, ...menu].join("\n")), got.text());
  }
  // Codex draws no rule: its prompt starts with its question, and one of an earlier turn says nothing
  const asks = ["  Would you like to run the following command?", "", "  Reason: to restart.", "", "  $ kubectl rollout restart deploy/api"];
  const codex = ["› please go", "", RULE, "• Working", "", ...asks, "", "› 1. Yes, proceed (y)", "  2. No (esc)", "", "  Press enter to confirm or esc to cancel"];
  const got = await stopped(codex, 330, [{ key: "1", label: "Yes, proceed (y)" }, { key: "2", label: "No (esc)" }]);
  assert.equal(got.text(), asks.join("\n"));
});

test("with_a_mouse_the_text_gives_way_too_and_a_draft_out_of_sight_has_Reply", async () => {
  const mouse = await open("inbox", { state: replying() });
  assert.equal((await measured(mouse, 600)).pre.style.maxHeight, "", "where there is room nothing changes");
  const got = await measured(mouse, 760);
  assert.equal(got.pre.style.maxHeight, "284px");
  assert.equal(got.replies().length, 0);
  for (const [more, count] of [[{ draft: "Hi Ann" }, 1], [{}, 0]]) {
    const page = await itemPage({ touch: true, phone: true, list: people([mail(1, more)]) });
    chosen(page, "Item 1"); later(page);
    assert.equal((await measured(page, 1200)).replies().length, count);
  }
});

test("an_item_opens_at_its_top", async () => {
  const page = await open("inbox", { state: replying(), phone: true, touch: true });
  const box = page.view("inbox"), read = box.querySelector(".read");
  // a browser does not move what is not shown, and puts the old place back when it is shown again
  Object.defineProperty(read, "scrollTop", { get() { return this.scrolled || 0; },
    set(v) { if (box.classList.contains("open")) this.scrolled = v; } });
  page.click(box.querySelector(".row")); await page.settle();
  read.scrollTop = 228;
  await press(page, read, "‹ Inbox");
  page.fire("popstate");
  later(page);
  page.click(box.querySelector(".row")); await page.settle();
  assert.equal(read.scrollTop, 0);
  // folding and coming back keeps the place
  read.scrollTop = 120;
  page.type(read.querySelector("textarea"), "half");
  page.width(false); page.width(true);
  assert.equal(read.scrollTop, 120);
});

test("the_output_of_a_session_holds_a_swipe_only_when_it_scrolls", async () => {
  const page = await open("work");
  page.click(line(page, "beta"));
  const out = panel(line(page, "beta")).querySelector(".screen");
  for (const [height, scrolls] of [[200, false], [900, true]]) {
    later(page);
    Object.assign(out, { scrollHeight: height, clientHeight: 240 });
    await press(page, panel(line(page, "beta")), "Show output");
    assert.equal(out.classList.contains("scrolls"), scrolls);
  }
});

// The pure parts of the Work view: how tickets and sessions are sorted and how repeated briefs are folded. Made-up data.
import assert from "node:assert/strict";
import test from "node:test";

import { ticketGroups, sessionRows, sessionLines, passedToday } from "../ui/work.js";
import { createLives, createSender, sessionKey } from "../ui/send.js";
import { foldEvents } from "../ui/history.js";
import { forCustomer } from "../followups.js";

const NOW = 1_000_000;
const report = (file, ago, status = null, round = 1) => ({ file, agent: file.replace(".md", ""), mtime: NOW - ago, status, why: "", round });
const ticket = (id, reports) => ({ id, title: id, mtime: Math.max(NOW - 30 * 86400, ...reports.map(r => r.mtime)), cost: 0, reports });
const space = (repo, tickets, customer = "acme") => ({ customer, repo, path: `/w/${customer}/${repo}`, tickets, needs: [] });
const state = (workspaces, more = {}) => ({ now: NOW, workspaces, terminals: [], questions: { open: [], history: [] }, stuck: [], ...more });
const shape = groups => groups.map(g => [g.id, g.folded, g.rows.map(r => r.t.id)]);

test("failed_comes_first_and_quiet_is_folded", () => {
  const d = state([space("api", [
    ticket("A-quiet", [report("builder.md", 3 * 86400)]),
    ticket("A-pass", [report("builder.md", 60, "pass")]),
    ticket("A-new", [report("brief.md", 10)]),
    ticket("A-stale", [report("brief.md", 2 * 86400)]),
    ticket("A-busy", [report("brief.md", 500), report("builder.md", 90)]),
    ticket("A-fail", [report("builder.md", 300, "pass"), report("reviewer.md", 100, "fail")]),
    ticket("A-past", [report("reviewer.md", 300, "fail"), report("verifier.md", 200, "pass")]),
    ticket("A-fixed", [report("reviewer.md", 300, "fail"), report("reviewer.md", 250, "pass")]),
  ])]);
  const got = ticketGroups(d, "");
  assert.deepEqual(shape(got), [
    ["failed", false, ["A-fail"]],          // the newest report decides
    ["progress", false, ["A-busy"]],
    ["briefed", false, ["A-new"]],          // nothing but a brief, and it still moves
    ["passed", true, ["A-pass", "A-past", "A-fixed"]],
    ["quiet", true, ["A-stale", "A-quiet"]],
  ]);
  const earlier = Object.fromEntries(got.flatMap(g => g.rows.map(r => [r.t.id, r.earlier.map(x => x.file)])));
  assert.deepEqual([earlier["A-past"], earlier["A-fail"], earlier["A-fixed"]], [["reviewer.md"], [], []],
    "another agent's fail that still stands is noted, without moving the ticket");
  const both = state([space("api", [ticket("A-1", [report("builder.md", 5)])]), space("web", [ticket("W-1", [report("builder.md", 5)])])]);
  assert.deepEqual(shape(ticketGroups(both, "/w/acme/web")), [["progress", false, ["W-1"]]], "one repo");
  assert.deepEqual(shape(ticketGroups(both, "/w/acme/web/src")), [["progress", false, ["W-1"]]], "a folder inside it");
});

test("round_four_or_higher_is_marked", () => {
  const d = state([space("api", [
    ticket("R-3", [report("builder.md", 10, "pass", 3)]),
    ticket("R-4", [report("builder.md", 20, "pass", 4)]),
    ticket("R-old", [report("builder.md", 2 * 86400, "pass", 6)]),      // only a ticket that moved in the last day
  ])]);
  const marked = Object.fromEntries(ticketGroups(d, "").flatMap(g => g.rows.map(r => [r.t.id, r.rounds])));
  assert.deepEqual(marked, { "R-3": 0, "R-4": 4, "R-old": 0 });
});

test("new_briefs_of_one_ticket_within_an_hour_become_one_line_with_a_count", () => {
  const brief = (ago, id = "A-1", repo = "api") => ({ ts: NOW - ago, kind: "brief", ticket: id, repo });
  const events = [brief(0), brief(100, "B-2"), { ts: NOW - 200, kind: "report", ticket: "A-1", repo: "api" }, brief(3000),
                  brief(3500, "A-1", "web"), brief(3600), brief(3700), brief(3800)];
  assert.deepEqual(foldEvents(events).map(e => [NOW - e.ts, e.ticket, e.repo, e.count || 1]), [
    [0, "A-1", "api", 3], [100, "B-2", "api", 1], [200, "A-1", "api", 1], [3500, "A-1", "web", 1], [3700, "A-1", "api", 2],
  ]);
  assert.equal(events[0].count, undefined, "the state is not changed");
});

test("a_customer_sees_only_his_tickets", () => {
  const d = state([space("api", [ticket("A-1", [report("builder.md", 5)])]), space("portal", [ticket("G-1", [report("builder.md", 5)])], "globex")],
    { agents: [], targets: [], today: { events: [] }, warnings: [] });
  assert.deepEqual(shape(ticketGroups(forCustomer(d, { id: "globex", name: "Globex" }), "")), [["progress", false, ["G-1"]]]);
});

test("sessions_that_need_you_come_first_and_long_work_is_marked", () => {
  const term = (address, status, more) => ({ address, status, agent: "claude", name: "s" + address, cwd: "/w/acme/api", ...more });
  const d = state([space("api", [])], {
    terminals: [term("1", "idle"), term("2", "working"), term("3", "done"), term("4", "blocked"), term("5", "done"), term("6", "working", { agent: "zsh" })],
    questions: { open: [{ address: "3", ask: false }, { address: "5", ask: true }], history: [] },
    stuck: [{ address: "2", minutes: 45 }],
  });
  assert.deepEqual(sessionRows(d).map(r => [r.address, r.state, r.says, r.minutes]), [
    ["4", "need", "stopped on a prompt", 0],
    ["5", "need", "waits for your reply", 0],
    ["2", "working", "working", 45],
    ["3", "told", "finished, nothing asked", 0],
    ["1", "idle", "idle", 0],
  ]);
  assert.deepEqual(sessionRows(d)[0].repos.map(ws => ws.repo), ["api"]);
});

const terminal = (address, more) => ({ address, status: "working", agent: "claude", name: "s" + address, cwd: "/w/acme/api", customer: "acme", ...more });

test("a_second_click_within_a_second_sends_nothing", async () => {
  let clock = 0;
  const posted = [], alpha = terminal("t1"), beta = terminal("t2");
  const sender = createSender(async (path, body) => { posted.push(body.address); return { ok: true }; }, () => [alpha, beta], () => clock);
  const click = (ms, to) => { clock = ms; return sender.send("/api/control", { address: to.address, action: "interrupt" }, sessionKey(to)); };
  assert.deepEqual(await click(0, alpha), { ok: true });
  for (const ms of [0, 150, 300, 600, 900]) assert.equal(await click(ms, beta), null, `${ms} ms`);
  assert.deepEqual(posted, ["t1"]);
  await click(1000, beta);
  assert.deepEqual(posted, ["t1", "t2"]);
});

test("the_second_counts_from_the_answer_of_a_slow_click", async () => {
  let clock = 0, answer;
  const sender = createSender(() => new Promise(done => { answer = done; }), () => [], () => clock);
  const first = sender.send("/api/start", { ws: "/w", task: "x" });
  clock = 5000; answer({ ok: true }); await first;
  clock = 5900;
  assert.equal(await sender.send("/api/start", { ws: "/w", task: "x" }), null);
});

test("lines_keep_their_order_while_a_panel_is_open", () => {
  const rows = terms => sessionRows(state([space("api", [])], { terminals: terms }));
  const line = (row, open = false, text = "") => [row.key, { row, open, text }];
  const before = rows([terminal("1"), terminal("2")]), order = before.map(r => r.key);
  // alpha went idle, a new one came: by state beta and the new one would be first
  const now = rows([terminal("1", { status: "idle" }), terminal("2"), terminal("3", { status: "blocked" })]);
  const drawn = known => sessionLines(now, new Map(known), order, "").map(r => r.address);
  assert.deepEqual(drawn([line(before[0], true), line(before[1])]), ["1", "2", "3"]);
  assert.deepEqual(drawn([line(before[0]), line(before[1])]), ["3", "2", "1"], "nothing open: sorted as always");
  const only = rows([terminal("2")]);
  const left = open => sessionLines(only, new Map([line(before[0], open), line(before[1], true)]), order, "").map(r => [r.address, !!r.gone]);
  assert.deepEqual(left(false), [["1", true], ["2", false]], "an ended one stays in its place");
  assert.deepEqual(sessionLines(only, new Map([line(before[0]), line(before[1])]), order, "").map(r => r.address), ["2"]);
});

test("an_address_that_another_session_has_gets_neither_the_text_nor_the_message", async () => {
  const mine = terminal("t1"), renamed = terminal("t1", { name: "other title" });
  for (const other of [terminal("t1", { agent: "codex" }), terminal("t1", { cwd: "/w/globex/portal", customer: "globex" })]) {
    const posted = [];
    const sender = createSender(async (path, body) => { posted.push(body); return { ok: true }; }, () => [other]);
    const got = await sender.send("/api/message", { address: "t1", text: "drop the test table" }, sessionKey(mine));
    assert.equal(got.ok, false);
    assert.deepEqual(posted, []);
    const was = sessionRows(state([], { terminals: [mine] }))[0], is = sessionRows(state([], { terminals: [other] }));
    const lines = sessionLines(is, new Map([[was.key, { row: was, open: false, text: "drop the test table" }]]), [was.key], "");
    assert.deepEqual(lines.map(r => [r.key === was.key, !!r.gone]), [[false, false], [true, true]], "the text stays with the ended line");
  }
  assert.equal(sessionKey(mine), sessionKey(renamed), "a new title is the same session");
  // the same tool in the same folder is told apart by the gap: it was gone while Herdr answered
  const lives = createLives();
  lives.see([mine]);
  const who = lives.of(mine);
  lives.see([], false);      // Herdr does not answer: nothing ended
  lives.see([renamed]);
  assert.equal(lives.of(renamed), who);
  lives.see([]);
  lives.see([mine]);
  assert.notEqual(lives.of(mine), who);
  const sender = createSender(async () => ({ ok: true }), () => [mine], undefined, { keyOf: lives.of });
  assert.equal((await sender.send("/api/message", { address: "t1", text: "x" }, who)).ok, false, "the old one's words go nowhere");
  // what the page showed of it goes along: the server looks at the live session and compares
  const posted = [], last = createSender(async (path, body) => { posted.push(body); return { ok: true }; }, () => [terminal("t1", { turn: 4 })]);
  await last.send("/api/control", { address: "t1", action: "end" }, sessionKey(mine));
  assert.deepEqual(posted, [{ address: "t1", action: "end", seen: { agent: "claude", cwd: "/w/acme/api", turn: 4, status: "working" } }]);
});

test("passed_today_counts_the_report_that_passed_today", () => {
  const noon = new Date(2026, 0, 15, 12).getTime() / 1000, at = (file, hours, status) => ({ file, agent: file, mtime: noon - hours * 3600, status, round: 1 });
  const t = (id, reports, mtime) => ({ id, title: id, cost: 0, reports, mtime: mtime ?? Math.max(...reports.map(r => r.mtime)) });
  const d = state([space("api", [
    t("today", [at("reviewer.md", 1, "pass")]),
    t("yesterday", [at("reviewer.md", 20, "pass")], noon),      // a file of nobody on the roster was written today
    t("failed", [at("reviewer.md", 1, "fail")]),
  ])], { now: noon });
  assert.equal(passedToday(d), 1);
});

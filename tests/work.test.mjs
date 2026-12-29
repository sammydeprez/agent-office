// The pure parts of the Work view: how tickets and sessions are sorted and how repeated briefs are folded. Made-up data.
import assert from "node:assert/strict";
import test from "node:test";

import { ticketGroups, sessionRows } from "../ui/work.js";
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

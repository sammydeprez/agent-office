// What the inbox lists and counts. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";
import { rows, standing } from "../ui/inbox.js";

const question = (id, askedAt, more) => ({ id, name: "Bo" + id, address: "t" + id, kind: "blocked", ask: true, title: "Question " + id, askedAt, customer: "acme", ...more });
const item = (id, since, more) => ({ id, part: "waiting_on_you", summary: "Item " + id, author: "Ann", source: "slack", group: "", since, old: false, customer: "acme", customerName: "Acme", ...more });
const state = (open = [], more) => ({ now: 10_000, customers: [{ id: "acme", name: "Acme" }, { id: "globex", name: "Globex" }], brokenCustomers: [],
  questions: { open, history: [] }, workspaces: [], ...more });
const fakeLists = (items = [], { sure = true, closed = [], mine = [] } = {}) => {
  const of = (list, id) => list.filter(x => !id || x.customer === id);
  return { items: (part, id) => of(part === "closed" ? closed : items.filter(i => i.part === part), id),
    closedByMe: id => mine.filter(c => !id || c.item.customer === id),
    count: id => { const waiting = of(items, id).filter(i => i.part === "waiting_on_you");
      return { n: waiting.filter(i => !i.old).length, older: waiting.filter(i => i.old).length, sure, reading: false }; } };
};
const shown = got => got.groups.map(g => [g.id, g.folded, g.rows.map(r => r.text)]);

test("agents_first_longest_waiting_on_top", () => {
  const got = rows(state([question(1, 9000), question(2, 500)]), fakeLists([item(7, 9999)]), "waiting_on_you", "", "");
  assert.deepEqual(shown(got), [["agents", false, ["Question 2", "Question 1"]], ["people", false, ["Item 7"]]]);
});

test("people_newest_first_then_older_folded", () => {
  const lists = fakeLists([item(1, 100), item(2, 300), item(3, 50, { old: true }), item(4, 80, { old: true })],
    { closed: [item(5, 1)], mine: [{ item: item(6, 2), what: "Done", at: 9000 }] });
  const got = rows(state(), lists, "waiting_on_you", "", "");
  assert.deepEqual(shown(got), [["people", false, ["Item 2", "Item 1"]], ["older", true, ["Item 4", "Item 3"]],
    ["closed", true, ["Item 5"]], ["mine", true, ["Item 6"]]]);
  assert.equal(got.count, 2);
});

test("badge_is_agents_plus_people_without_older", () => {
  const d = state([question(1, 1), question(2, 2, { customer: "globex" }), question(3, 3, { ask: false })]);
  const items = [item(1, 1), item(2, 2), item(3, 3, { old: true }), item(4, 4, { part: "news" })];
  assert.equal(standing(d, fakeLists(items), "").n, 4);
  assert.equal(standing(d, fakeLists(items), "acme").n, 3);
  assert.equal(standing(d, fakeLists(items), "").text, "4");
  const unsure = standing(d, fakeLists(items, { sure: false }), "");
  assert.deepEqual([unsure.text, unsure.words], ["4+", "2 questions for you, 2 waiting on you, not everything was checked"]);
  const only = standing(state([question(1, 1)]), fakeLists(), "");
  assert.deepEqual([only.n, only.words], [1, "1 question for you"], "never \"nothing waiting\" while an agent waits");
  assert.equal(standing(state(), fakeLists(), "").words, "nothing waiting on you");
  assert.equal(standing(state(), fakeLists([item(1, 1, { old: true })]), "").words, "nothing new waiting on you, 1 older");
});

test("finished_without_question_is_folded_and_not_counted", () => {
  const got = rows(state([question(1, 1, { ask: false, title: "Done it" })]), fakeLists(), "waiting_on_you", "", "");
  assert.deepEqual(shown(got), [["finished", true, ["Done it"]]]);
  assert.equal(got.count, 0);
});

test("search_looks_in_name_summary_source_and_customer", () => {
  const d = state([question(1, 1, { customer: "globex" })]);
  const lists = fakeLists([item(1, 1, { author: "Zoe" }), item(2, 2, { source: "gitlab", old: true }), item(3, 3, { summary: "Refunds" })]);
  const found = q => rows(d, lists, "waiting_on_you", "", q).groups.flatMap(g => g.rows.map(r => r.text));
  assert.deepEqual(found("zoe"), ["Item 1"]);
  assert.deepEqual(found("GitLab"), ["Item 2"]);
  assert.deepEqual(found("refund"), ["Refunds"]);
  assert.deepEqual(found("globex"), ["Question 1"]);
  assert.deepEqual(found("bo1"), ["Question 1"]);
  assert.equal(rows(d, lists, "waiting_on_you", "", "gitlab").groups[0].folded, false, "what is searched for is not folded away");
});

test("board_lines_are_not_in_the_inbox", () => {
  const d = state([], { workspaces: [{ repo: "api", needs: [{ text: "API-77 waits for the user", section: "Blocked" }], tickets: [] }] });
  for (const part of ["waiting_on_you", "to_do", "waiting_on_them", "news"])
    assert.deepEqual(rows(d, fakeLists(), part, "", "").groups, []);
});

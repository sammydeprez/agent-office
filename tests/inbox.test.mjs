// What the inbox lists and counts. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";
import { rows, standing, elsewhere, opening } from "../ui/inbox.js";
import { guard } from "../ui/guard.js";
import { createDrafts } from "../ui/drafts.js";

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

test("the_first_column_names_the_source_in_to_do_and_for_your_own_message", () => {
  const lists = fakeLists([item(1, 1, { part: "to_do", source: "devcenter" }), item(2, 2, { byMe: true, source: "jira" }), item(3, 3)]);
  const first = (part, search = "") => rows(state(), lists, part, "", search).groups.flatMap(g => g.rows.map(r => [r.first, r.who]));
  assert.deepEqual(first("to_do"), [["Dev Center", "Ann"]]);
  assert.deepEqual(first("waiting_on_you"), [["Ann", "Ann"], ["Jira", "Ann"]]);
  assert.deepEqual(first("to_do", "ann"), [["Dev Center", "Ann"]], "the search keeps finding by author");
  const asked = rows(state([question(4, 4)]), fakeLists(), "waiting_on_you", "", "").groups[0].rows[0];
  assert.equal(asked.first, "Bo4");
});

test("board_lines_are_not_in_the_inbox", () => {
  const d = state([], { workspaces: [{ repo: "api", needs: [{ text: "API-77 waits for the user", section: "Blocked" }], tickets: [] }] });
  for (const part of ["waiting_on_you", "to_do", "waiting_on_them", "news"])
    assert.deepEqual(rows(d, fakeLists(), part, "", "").groups, []);
});

test("agents_of_another_customer_are_named", () => {
  const d = state([question(1, 1), question(2, 2, { ask: false }), question(3, 3, { customer: "globex" })]);
  assert.equal(elsewhere(d, ""), "", "all customers hides nobody");
  assert.equal(elsewhere(d, "globex"), "1 agent stopped at Acme.");
  assert.equal(elsewhere(state([question(1, 1), question(2, 2)]), "globex"), "2 agents stopped at Acme.");
  assert.equal(elsewhere(state([question(1, 1), question(2, 2, { customer: "" })]), "globex"), "2 agents stopped elsewhere.");
  assert.equal(elsewhere(state([question(3, 3, { customer: "globex" })]), "globex"), "");
});

test("a_second_click_never_sends_on_what_you_did_not_choose", () => {
  let clock = 5000;
  const g = guard(() => clock), at = ms => { clock = 5000 + ms; };
  const held = () => [g.locked(false), g.locked(true), g.rows(false), g.rows(true), g.quiet(400)];
  assert.deepEqual(held(), [false, false, false, false, false]);
  g.moved();                                          // an action, and the next item slid in
  for (const later of [0, 120, 300]) { at(later); assert.deepEqual(held(), [true, true, false, true, true], `${later} ms`); }
  for (const later of [400, 600, 900]) { at(later); assert.deepEqual(held(), [true, true, false, false, false], `${later} ms`); }
  at(1000); assert.deepEqual(held(), [false, false, false, false, false]);
  at(0); g.moved(); at(100); g.chose();               // he picked it himself: at once, on a phone after 0.4 s
  assert.deepEqual([g.locked(false), g.locked(true)], [false, true]);
  at(400); assert.equal(g.locked(true), false);
  at(0); g.moved(true);                               // opened from another view: the rows wait too, everywhere
  for (const later of [0, 500, 999]) { at(later); assert.deepEqual([g.locked(false), g.locked(true), g.rows(false), g.rows(true)], [true, true, true, true], `${later} ms`); }
  at(1000); assert.deepEqual([g.locked(false), g.rows(false)], [false, false]);
});

test("one_question_is_opened_by_its_id_wherever_it_is", () => {
  const d = state([question(1, 1), question(2, 2, { customer: "globex" }), question(3, 3, { ask: false, customer: "" })]);
  assert.deepEqual(opening(d, "", "1"), undefined, "an id is what the server gave, not a lookalike");
  assert.deepEqual(opening(d, "", 1), { selected: { key: "q:1", kind: "agent", customer: "acme" }, otherCustomer: false, group: "agents" });
  assert.equal(opening(d, "acme", 2).otherCustomer, true);
  assert.equal(opening(d, "globex", 2).otherCustomer, false);
  assert.deepEqual(opening(d, "acme", 3), { selected: { key: "q:3", kind: "told", customer: "" }, otherCustomer: true, group: "finished" });
  assert.equal(opening(d, "", 4), undefined, "not open any more");
  assert.equal(opening(null, "", 1), undefined);
});

test("a_changed_draft_goes_an_hour_after_closing_or_after_30_days", () => {
  const kept = new Map([["office.customer", "acme"]]);
  const storage = { getItem: k => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: k => kept.delete(k),
    get length() { return kept.size; }, key: i => [...kept.keys()][i] };
  let clock = 0;
  const drafts = createDrafts(() => storage, () => clock);
  const [one, two, three] = [1, 2, 3].map(id => item(id, 0, { draft: "Theirs" }));
  for (const it of [one, two, three]) drafts.keep(it, "Mine " + it.id);
  drafts.keep(three, "Theirs");                       // unchanged again: nothing to keep
  assert.equal(drafts.changed(three), null);
  const open = new Set([1, 2]);
  const sweep = () => drafts.sweep((customer, id) => open.has(id));
  const left = () => [one, two].map(it => drafts.changed(it));
  open.delete(1); sweep();                            // closed here or elsewhere
  clock = 3600 * 1000; sweep();
  assert.deepEqual(left(), ["Mine 1", "Mine 2"], "Undo still has it");
  open.add(1); sweep(); open.delete(1); sweep();      // undone and closed again: a new hour
  clock += 3600 * 1000 + 1;
  drafts.sweep(() => null);                           // a list that cannot tell removes nothing
  assert.deepEqual(left(), ["Mine 1", "Mine 2"]);
  sweep();
  assert.deepEqual(left(), [null, "Mine 2"]);
  clock = 30 * 86400 * 1000 + 1; sweep();
  assert.deepEqual(left(), [null, null]);
  assert.deepEqual([...kept.keys()], ["office.customer"]);
});

// Saving, undo and failures of the follow-ups. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";
import { createLists, doneText } from "../followups.js";

const tick = () => new Promise(done => setImmediate(done));

const item = (id, more) => ({ id, part: "waiting_on_you", summary: "Item " + id, draft: "", link: "", source: "slack", author: "Ann",
  at: 1000, until: null, group: "", madeBy: "", since: 1000, old: false, ...more });
const listing = (items, more) => ({ level: "read", checkedAt: 2000, plannedAt: 1000, workedAt: 2000, running: false, left: 0, notJudged: "",
  lastError: null, boardProblems: [], sources: [], channels: [], closedForYou: [], ...more,
  parts: { waiting_on_you: items, to_do: [], waiting_on_them: [], news: [] } });

// The server: what each customer's list holds now. `hold` keeps reads or posts back until the test lets them go.
function fakeServer(lists) {
  const s = { lists, said: {}, posts: [], reads: [], holdReads: false, holdPosts: false, answer: () => ({ ok: true, error: "" }) };
  s.fetch = url => {
    const asked = new URL(url, "http://x"), id = asked.searchParams.get("customer"), item = asked.searchParams.get("item");
    const seen = structuredClone(item ? s.said[item] : s.lists[id]);            // as it was when it was asked
    const reply = () => (seen ? { ok: true, json: async () => seen } : { ok: false, json: async () => ({ error: "That customer is not known." }) });
    return new Promise(done => { const read = { id, item, go: () => done(reply()) }; s.reads.push(read); if (!s.holdReads) read.go(); });
  };
  s.post = (path, body) => new Promise(done => {
    const post = { path, body, go: () => {
      const r = s.answer(body), l = s.lists[body.customer];
      const states = { done: "done", not_mine: "not_mine", snooze: "snoozed" };
      if (r.ok && states[body.action]) {
        const it = l.parts.waiting_on_you.find(i => i.id === body.item);
        l.parts.waiting_on_you = l.parts.waiting_on_you.filter(i => i !== it);
        if (it) l.closedByYou = [{ ...it, state: states[body.action], until: body.until || null, closedAt: 5000 }, ...(l.closedByYou || [])];
      } else if (r.ok && body.action === "reopen") l.closedByYou = (l.closedByYou || []).filter(i => i.id !== body.item);
      done(r);
    } };
    s.posts.push(post);
    if (!s.holdPosts) post.go();
  });
  return s;
}

// The lists as the page holds them, with `chosen` in the switch ("" = all customers)
async function open(lists, chosen = "acme") {
  const server = fakeServer(lists);
  const customers = Object.keys(lists).map(id => ({ id, name: id[0].toUpperCase() + id.slice(1) }));
  const state = { customers, brokenCustomers: [] };
  let wanted = chosen, clock = 5_000_000, changes = 0;
  const followups = createLists({ post: server.post, token: "t", fetch: server.fetch, now: () => clock, onChange: () => { changes++; } });
  const page = {
    server, followups, state,
    update: async () => { followups.setState(state, wanted); await tick(); },
    choose: async id => { wanted = id; await page.update(); },
    later: ms => { clock += ms; },
    changes: () => changes,
    waiting: (id = wanted) => followups.items("waiting_on_you", id).map(i => i.summary),
    undoLines: (id = wanted) => followups.closedByMe(id).map(c => `${c.what}: ${c.item.summary}`),
    async press(action, id, options) {          // on the item with this number
      const it = followups.items("waiting_on_you", wanted).find(i => i.id === id);
      const done = followups.act(it, action, options);
      await tick();
      return { done, item: it };
    },
    failures: () => followups.failures().map(f => f.text),
  };
  await page.update();
  return page;
}

test("done_leaves_the_list_and_can_be_undone", async () => {
  const page = await open({ acme: listing([item(1), item(2, { source: "jira" })]) });
  const first = await page.press("done", 1);
  assert.deepEqual(await first.done, { ok: true, error: "" });
  assert.deepEqual(page.server.posts.map(p => [p.path, p.body]), [["/api/followups/act", { customer: "acme", item: 1, action: "done" }]]);
  assert.deepEqual(page.waiting(), ["Item 2"]);
  assert.deepEqual(page.undoLines(), ["Done: Item 1"]);
  await page.press("done", 2);
  assert.deepEqual(page.undoLines(), ["Done: Item 1", "Done here, not changed in Jira: Item 2"]);
  const [closed] = page.followups.closedByMe("");
  assert.deepEqual([closed.item.customer, closed.item.customerName, closed.at], ["acme", "Acme", 5000]);

  page.server.lists.acme.parts.waiting_on_you = [item(1)];      // the server has it back
  await page.followups.undo(closed.item);
  assert.deepEqual(page.server.posts.at(-1).body, { customer: "acme", item: 1, action: "reopen" });
  assert.deepEqual(page.waiting(), ["Item 1"]);
  assert.deepEqual(page.undoLines(), ["Done here, not changed in Jira: Item 2"]);
  const reloaded = await open(page.server.lists);             // or the other device
  assert.deepEqual(reloaded.undoLines(), ["Done here, not changed in Jira: Item 2"]);
  assert.equal(doneText("devcenter"), "Done here, not changed in Dev Center");
  assert.equal(doneText("github"), "Done here, not changed in GitHub");        // an issue stays open there
  page.later(3600 * 1000 + 1);
  assert.deepEqual(page.undoLines(), [], "after an hour the line is gone");
});

test("a_failed_save_keeps_the_item_and_says_why", async () => {
  const page = await open({ acme: listing([item(1)]) });
  page.server.answer = () => ({ ok: false, error: "Disk full" });
  const before = page.changes();
  const { done } = await page.press("done", 1);
  assert.deepEqual(await done, { ok: false, error: "Disk full" });
  assert.deepEqual(page.waiting(), ["Item 1"]);
  assert.deepEqual(page.undoLines(), []);
  assert.deepEqual(page.failures(), [], "the caller can still show it where it happened");
  assert.ok(page.changes() > before);
});

test("a_failed_save_after_a_customer_switch_names_the_item", async () => {
  const page = await open({ acme: listing([item(1)]), globex: listing([item(9)]) });
  page.server.holdPosts = true;
  page.server.answer = () => ({ ok: false, error: "Disk full" });
  await page.press("done", 1);
  await page.choose("globex");
  page.server.posts[0].go();
  await tick();
  assert.deepEqual(page.failures(), ["Acme: \"Done\" was not saved for \"Item 1\": Disk full"]);
  page.followups.dismissFailures();
  assert.deepEqual(page.failures(), []);

  await page.choose("acme");
  await page.press("snooze", 1, { until: 90_000, name: "Tomorrow" });
  await page.choose("");
  page.server.posts[1].go();
  await tick();
  assert.deepEqual(page.failures(), ["Acme: \"Tomorrow\" was not saved for \"Item 1\": Disk full"]);
  await page.choose("globex");      // another choice starts with a clean sheet
  assert.deepEqual(page.failures(), []);
});

test("a_list_read_before_a_click_does_not_bring_the_item_back", async () => {
  const page = await open({ acme: listing([item(1), item(2)]) });
  page.server.holdReads = true;
  await page.update();                       // a read is on its way, with item 1 in it
  const stale = page.server.reads.at(-1), before = page.server.reads.length;
  await page.press("done", 1);
  page.server.holdReads = false;
  stale.go();
  await tick();
  assert.deepEqual(page.waiting(), ["Item 2"]);
  assert.deepEqual(page.undoLines(), ["Done: Item 1"]);
  assert.ok(page.server.reads.length > before, "it is read again");
});

test("two_clicks_at_once_both_stay", async () => {
  const page = await open({ acme: listing([item(1), item(2), item(3)]) });
  page.server.holdPosts = true;
  await page.press("done", 1);
  await page.press("not_mine", 2);
  const before = page.server.reads.length;
  page.server.posts[1].go();
  await tick();
  assert.equal(page.server.reads.length, before, "no read while the other click is being saved");
  assert.deepEqual(page.undoLines(), ["Not mine: Item 2"]);
  page.server.posts[0].go();
  await tick();
  assert.deepEqual(page.waiting(), ["Item 3"]);
  assert.deepEqual(page.undoLines(), ["Not mine: Item 2", "Done: Item 1"]);
});

test("a_refresh_that_fails_says_so", async () => {
  const page = await open({ acme: listing([item(1)]) });
  page.server.holdPosts = true;
  page.server.answer = () => ({ ok: false, error: "A run is already going on." });
  const done = page.followups.refresh("acme");
  assert.equal(page.followups.list("acme").running, true);
  page.server.posts[0].go();
  assert.deepEqual(await done, { ok: false, error: "A run is already going on." });
  assert.equal(page.server.posts[0].path, "/api/followups/refresh");
  assert.equal(page.followups.list("acme").running, false);
});

test("an_item_with_a_new_message_leaves_the_undo_list", async () => {
  const page = await open({ acme: listing([item(1)]) });
  await page.press("done", 1);
  assert.deepEqual(page.undoLines(), ["Done: Item 1"]);
  page.server.lists.acme.parts.waiting_on_you = [item(1, { summary: "Item 1, again" })];
  page.server.lists.acme.closedByYou = [];          // open again, so the server no longer names it
  await page.update();
  assert.deepEqual(page.waiting(), ["Item 1, again"]);
  assert.deepEqual(page.undoLines(), []);
});

test("other_customers_are_read_three_at_a_time", async () => {
  const names = ["a", "b", "c", "d", "e", "f"];
  const page = await open({}, "");
  page.server.lists = Object.fromEntries(names.map(n => [n, listing([])]));
  page.server.holdReads = true;
  page.state.customers = names.map(id => ({ id, name: id }));
  page.followups.setState(page.state);
  page.followups.setState(page.state);
  assert.deepEqual(page.server.reads.map(r => r.id), ["a", "b", "c"]);
  page.server.reads[0].go();
  await tick();
  assert.deepEqual(page.server.reads.map(r => r.id), ["a", "b", "c", "d"]);
});

test("under_all_customers_every_list_is_as_fresh_as_a_chosen_one", async () => {
  const page = await open({ acme: listing([item(1)]), globex: listing([item(9)]) }, "");
  page.server.lists.globex.parts.waiting_on_you = [item(9, { summary: "Production is down" })];
  await page.update();                       // the next state, seconds later
  assert.deepEqual(page.waiting(), ["Item 1", "Production is down"]);
  await page.choose("acme");                 // with one chosen, the others stay a minute
  page.server.lists.globex.parts.waiting_on_you = [item(9, { summary: "Fixed" })];
  await page.update();
  assert.deepEqual(page.waiting("globex"), ["Production is down"]);
  page.later(61_000);
  await page.update();
  assert.deepEqual(page.waiting("globex"), ["Fixed"]);
});

test("a_customer_whose_settings_broke_is_never_surely_empty", async () => {
  const page = await open({ acme: listing([item(1)]) });
  page.state.customers = [];
  page.state.brokenCustomers = [{ id: "acme", error: "customer.json: no name" }];
  await page.update();
  assert.deepEqual(page.followups.count("acme"), { n: 0, older: 0, sure: false, reading: false, words: "this customer's settings cannot be used" });
  assert.deepEqual(page.followups.unchecked("acme"), ["its settings cannot be used"]);
});

test("what_was_not_checked_is_said_and_the_desk_agrees", async () => {
  const source = (name, error, more) => ({ name, error, okAt: error ? null : 2000, failedSince: null, incomplete: false, ...more });
  const page = await open({ acme: listing([item(1)], { sources: [source("jira", "Jira answered (401)"), source("slack", "")], left: 2,
    boardProblems: [{ path: "/w/shop/.agent-work/board.md", error: "no table" }] }) });
  assert.deepEqual(page.followups.problems("acme").map(p => p.join(" ")), [
    "Jira failed Jira answered (401). Tickets may be missing or out of date. Renew the token in the Keychain, then Refresh.",
    "2 messages not judged yet They are not in the list below. The next check tries again; Refresh does it now.",
  ]);
  assert.deepEqual(page.followups.unchecked("acme"), ["Jira was not checked", "not every message was judged"]);
  assert.deepEqual(page.followups.desk("acme"), { id: "pm:acme", name: "Acme PM", state: "present", says: "1+ wait on you" });
  page.server.lists.acme.notJudged = "budget_usd ran out";
  await page.update();
  assert.match(page.followups.problems("acme")[1].join(" "), /Raise the budget in Settings, then Refresh\.$/);
  // a board that cannot be read is no alarm: the card in Settings tells it, and the count stays sure
  Object.assign(page.server.lists.acme, { left: 0, notJudged: "", sources: [] });
  await page.update();
  assert.deepEqual([page.followups.problems("acme"), page.followups.unchecked("acme"), page.followups.count("acme").sure], [[], [], true]);
  assert.equal(page.followups.desk("acme").says, "1 waits on you");
  // Azure DevOps has no token in the Keychain to renew
  Object.assign(page.server.lists.acme, { left: 0, notJudged: "", boardProblems: [], sources: [
    source("azure", "Azure DevOps is not signed in: run az login in a terminal")] });
  await page.update();
  assert.deepEqual(page.followups.problems("acme").map(p => p.join(" ")), [
    "Azure DevOps failed Azure DevOps is not signed in: run az login in a terminal. New items from Azure DevOps are missing until that is done. Then press Refresh."]);
  page.server.lists.acme.sources = [source("azure", "Azure DevOps refused access (403)")];
  await page.update();
  assert.match(page.followups.problems("acme")[0].join(" "), /Pull requests may be missing.*the account of az login may read the project/);
  // GitHub's 401 names the entry without the word Keychain, so that the card does not take it for old news once the entry is there
  page.server.lists.acme.sources = [source("github", "GitHub refused the token, or it has expired (401): make a new one and store it as agent-office-acme-github")];
  await page.update();
  assert.match(page.followups.problems("acme")[0].join(" "), /Pull requests and issues may be missing or out of date\. Renew the token in the Keychain, then Refresh\.$/);
  page.server.lists.acme.sources = [source("github", "GitHub is limiting requests")];
  await page.update();
  assert.match(page.followups.problems("acme")[0].join(" "), /New items from GitHub are missing until it works again/);
  // Dev Center has no token to paste either: its error says what to run
  for (const [error, advice] of [
    ["Dev Center needs a new sign-in: run python3 server.py sign-in acme devcenter in the folder of the office", /are missing until that is solved\. Then press Refresh\.$/],
    ["Dev Center ended the sign-in during the check (401)", /are missing until it works again\./],
    ["Dev Center refused access (403)", /are missing until it works again\. The next check tries again\.$/]]) {
    page.server.lists.acme.sources = [source("devcenter", error)];
    await page.update();
    assert.match(page.followups.problems("acme")[0].join(" "), advice);
  }
});

test("a_channel_switch_that_fails_goes_back", async () => {
  const page = await open({ acme: listing([], { channels: [{ id: "C1", name: "general", on: true }] }) });
  page.server.answer = () => ({ ok: false, error: "Disk full" });
  assert.deepEqual(await page.followups.setChannel("acme", "C1", false), { ok: false, error: "Disk full" });
  assert.deepEqual(page.server.posts.map(p => [p.path, p.body]), [["/api/followups/channel", { customer: "acme", channel: "C1", on: false }]]);
  assert.equal(page.followups.list("acme").data.channels[0].on, true);
});

test("one_unreadable_customer_leaves_the_others_and_the_count_unsure", async () => {
  const page = await open({ acme: listing([item(1)]), globex: listing([item(9)]) }, "");
  assert.deepEqual(page.followups.count(""), { n: 2, older: 0, sure: true, reading: false, words: "2 waiting on you" });
  delete page.server.lists.globex;
  page.later(61_000);
  await page.update();
  page.state.customers.push({ id: "globex2", name: "Globex 2" });      // and one whose list was never read
  await page.update();
  assert.deepEqual(page.followups.items("waiting_on_you", "").map(i => [i.customerName, i.summary]), [["Acme", "Item 1"], ["Globex", "Item 9"]]);
  assert.deepEqual(page.followups.count(""), { n: 2, older: 0, sure: false, reading: false, words: "2 waiting on you, not everything was checked" });
  assert.deepEqual(page.followups.count("acme"), { n: 1, older: 0, sure: true, reading: false, words: "1 waiting on you" });
  assert.deepEqual(page.followups.unchecked("globex2"), ["the list could not be read"]);
});

test("old_items_are_not_counted", async () => {
  const page = await open({ acme: listing([item(1), item(2, { old: true })]), globex: listing([item(3, { old: true })]) }, "");
  assert.deepEqual(page.followups.items("waiting_on_you", "").map(i => i.id), [1, 2, 3]);
  assert.deepEqual(page.followups.count(""), { n: 1, older: 2, sure: true, reading: false, words: "1 waiting on you" });
  assert.deepEqual(page.followups.count("globex"), { n: 0, older: 1, sure: true, reading: false, words: "nothing new waiting on you, 1 older" });
  assert.equal(page.followups.desk("globex").says, "Nothing new waits on you, 1 older");
});

test("messages_are_read_once_until_the_item_changes", async () => {
  const page = await open({ acme: listing([item(1)]) });
  const it = page.followups.items("waiting_on_you", "")[0];
  assert.deepEqual(await page.followups.messages(it), { error: "That customer is not known." });      // the fake's 404
  page.server.said["1"] = { messages: [{ author: "Ann", text: "Hello" }] };
  const reads = () => page.server.reads.filter(r => r.item === "1").length;
  assert.deepEqual(await page.followups.messages(it), page.server.said["1"]);      // a failure is not kept
  await page.followups.messages(it);
  assert.equal(reads(), 2);
  await page.followups.messages({ ...it, at: it.at + 1 });
  assert.equal(reads(), 3);
  page.server.said["1"] = { messages: [{ author: "Ann", text: "Hello, edited" }] };
  for (let i = 0; i < 3; i++) await page.update();      // the list is read again and nothing was checked: no message can have changed
  await page.followups.messages({ ...it, at: it.at + 1 });
  assert.equal(reads(), 3);
  const list = page.server.lists.acme;
  for (const checked of [{ checkedAt: 3000 }, { lastError: { at: 4000, text: "it stopped" } }, { sources: [{ name: "slack", okAt: 5000, error: "" }] }]) {
    page.server.said["1"] = { messages: [{ author: "Ann", text: "Hello, edited " + JSON.stringify(checked) }] };
    Object.assign(list, checked);            // a check went on, also one that stopped halfway: a message may have been edited
    await page.update();
    assert.deepEqual(await page.followups.messages({ ...it, at: it.at + 1 }), page.server.said["1"]);
  }
});

// Saving, undo and failures of the follow-ups. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom_stub.mjs";
import { createFollowups } from "../followups.js";

const tick = () => new Promise(done => setImmediate(done));

const item = (id, more) => ({ id, part: "waiting_on_you", summary: "Item " + id, draft: "", link: "", source: "slack", author: "Ann",
  at: 1000, until: null, group: "", madeBy: "", since: 1000, old: false, ...more });
const listing = (items, more) => ({ level: "read", checkedAt: 2000, plannedAt: 1000, workedAt: 2000, running: false, left: 0, notJudged: "",
  lastError: null, boardProblems: [], sources: [], channels: [], closedForYou: [], ...more,
  parts: { waiting_on_you: items, to_do: [], waiting_on_them: [], news: [] } });

// The server: what each customer's list holds now. `hold` keeps reads or posts back until the test lets them go.
function fakeServer(lists) {
  const s = { lists, posts: [], reads: [], holdReads: false, holdPosts: false, answer: () => ({ ok: true, error: "" }) };
  s.fetch = url => {
    const id = new URL(url, "http://x").searchParams.get("customer");
    const seen = structuredClone(s.lists[id]);            // as it was when it was asked
    const reply = () => (seen ? { ok: true, json: async () => seen } : { ok: false, json: async () => ({ error: "That customer is not known." }) });
    return new Promise(done => { const read = { id, go: () => done(reply()) }; s.reads.push(read); if (!s.holdReads) read.go(); });
  };
  s.post = (path, body) => new Promise(done => {
    const post = { path, body, go: () => {
      const r = s.answer(body), l = s.lists[body.customer];
      if (r.ok && body.action && body.action !== "reopen") l.parts.waiting_on_you = l.parts.waiting_on_you.filter(i => i.id !== body.item);
      done(r);
    } };
    s.posts.push(post);
    if (!s.holdPosts) post.go();
  });
  return s;
}

function h(tag, attrs, ...kids) {      // as in index.html
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") el.className = v; else if (k === "style") el.style.cssText = v;
    else if (typeof v === "function") el[k] = v; else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

// The page with its follow-ups, with `chosen` in the switch ("" = all customers)
async function open(lists, chosen = "acme") {
  install();
  const server = fakeServer(lists);
  globalThis.fetch = server.fetch;
  const customers = Object.keys(lists).map(id => ({ id, name: id[0].toUpperCase() + id.slice(1) }));
  const state = { customers, brokenCustomers: [], questions: { open: [], history: [] }, workspaces: [], terminals: [], agents: [], targets: [],
    today: { events: [] } };
  let wanted = chosen;
  const followups = createFollowups({ h, ago: () => "now", post: server.post, token: "t",
    item: (kind, text, src) => h("div", { class: kind }, text, " ", src),
    prefs: { get: () => wanted, set: (k, v) => { wanted = v; } },
    partTabs: (bar, labels) => bar.replaceChildren(...labels.map(() => h("button", { "aria-selected": "true" }))),
    redraw: () => followups.update(state), onList: () => {} });
  const root = document.getElementById("followups");
  const page = {
    server, followups, root,
    update: async () => { followups.update(state); await tick(); },
    waiting: () => root.querySelector("[data-p=\"waiting_on_you\"]"),
    cards: () => page.waiting().querySelectorAll(".fitem").filter(c => !c.className.includes("fgone")).map(c => c.querySelector(".what").textContent),
    undoLines: () => page.waiting().querySelectorAll(".fgone").map(c => c.querySelector(".src").textContent),
    async press(label, about) {          // the button `label` of the card or line that says `about`
      const box = about ? root.querySelectorAll(".fitem").find(c => c.textContent.includes(about)) : root;
      box.querySelectorAll("button").find(b => b.textContent === label).click();
      await tick();
    },
    async choose(name) {
      document.getElementById("customers").children.find(b => b.textContent.startsWith(name)).click();
      await tick();
    },
    missed: () => document.body.querySelector(".missed").children.map(p => p.textContent),
  };
  await page.update();
  return page;
}

test("done_leaves_the_list_and_can_be_undone", async () => {
  const page = await open({ acme: listing([item(1), item(2, { source: "jira" })]) });
  await page.press("Done", "Item 1");
  assert.deepEqual(page.server.posts.map(p => [p.path, p.body]), [["/api/followups/act", { customer: "acme", item: 1, action: "done" }]]);
  assert.deepEqual(page.cards(), ["Item 2"]);
  assert.deepEqual(page.undoLines(), ["Done: Item 1"]);
  await page.press("Done", "Item 2");
  assert.deepEqual(page.undoLines(), ["Done: Item 1", "Done here, not changed in Jira: Item 2"]);

  page.server.lists.acme.parts.waiting_on_you = [item(1)];      // the server has it back
  await page.press("Undo", "Item 1");
  assert.deepEqual(page.server.posts.at(-1).body, { customer: "acme", item: 1, action: "reopen" });
  assert.deepEqual(page.cards(), ["Item 1"]);
  assert.deepEqual(page.undoLines(), ["Done here, not changed in Jira: Item 2"]);
});

test("a_failed_save_keeps_the_item_and_says_why", async () => {
  const page = await open({ acme: listing([item(1)]) });
  page.server.answer = () => ({ ok: false, error: "Disk full" });
  await page.press("Done", "Item 1");
  assert.deepEqual(page.cards(), ["Item 1"]);
  assert.deepEqual(page.undoLines(), []);
  const card = page.waiting().querySelector(".fitem");
  assert.equal(card.querySelector(".err").textContent, "Not saved: Disk full");
  assert.ok(card.querySelectorAll("button").every(b => !b.disabled));
  assert.deepEqual(page.missed(), []);
});

test("a_failed_save_after_a_customer_switch_names_the_item", async () => {
  const page = await open({ acme: listing([item(1)]), globex: listing([item(9)]) });
  page.server.holdPosts = true;
  page.server.answer = () => ({ ok: false, error: "Disk full" });
  await page.press("Done", "Item 1");
  await page.choose("Globex");
  page.server.posts[0].go();
  await tick();
  assert.deepEqual(page.missed(), ["Acme: \"Done\" was not saved for \"Item 1\": Disk full"]);
  await page.choose("Acme");      // another choice starts with a clean sheet
  assert.deepEqual(page.missed(), []);
});

test("a_list_read_before_a_click_does_not_bring_the_item_back", async () => {
  const page = await open({ acme: listing([item(1), item(2)]) });
  page.server.holdReads = true;
  await page.update();                       // a read is on its way, with item 1 in it
  const stale = page.server.reads.at(-1), before = page.server.reads.length;
  await page.press("Done", "Item 1");
  page.server.holdReads = false;
  stale.go();
  await tick();
  assert.deepEqual(page.cards(), ["Item 2"]);
  assert.deepEqual(page.undoLines(), ["Done: Item 1"]);
  assert.ok(page.server.reads.length > before, "it is read again");
});

test("two_clicks_at_once_both_stay", async () => {
  const page = await open({ acme: listing([item(1), item(2), item(3)]) });
  page.server.holdPosts = true;
  await page.press("Done", "Item 1");
  await page.press("Not mine", "Item 2");
  const before = page.server.reads.length;
  page.server.posts[1].go();
  await tick();
  assert.equal(page.server.reads.length, before, "no read while the other click is being saved");
  assert.deepEqual(page.undoLines(), ["Not mine: Item 2"]);
  page.server.posts[0].go();
  await tick();
  assert.deepEqual(page.cards(), ["Item 3"]);
  assert.deepEqual(page.undoLines(), ["Done: Item 1", "Not mine: Item 2"]);
});

test("a_refresh_that_fails_says_so", async () => {
  const page = await open({ acme: listing([item(1)]) });
  page.server.answer = () => ({ ok: false, error: "A run is already going on." });
  await page.press("Refresh");
  assert.equal(page.server.posts[0].path, "/api/followups/refresh");
  const button = page.root.querySelectorAll("button").find(b => b.textContent === "Refresh");
  assert.equal(button.disabled, false);
  assert.ok(page.root.querySelectorAll(".err").some(e => e.textContent === "Not started: A run is already going on."));
});

test("an_item_with_a_new_message_leaves_the_undo_list", async () => {
  const page = await open({ acme: listing([item(1)]) });
  await page.press("Done", "Item 1");
  assert.deepEqual(page.undoLines(), ["Done: Item 1"]);
  page.server.lists.acme.parts.waiting_on_you = [item(1, { summary: "Item 1, again" })];
  await page.update();
  assert.deepEqual(page.cards(), ["Item 1, again"]);
  assert.deepEqual(page.undoLines(), []);
});

test("other_customers_are_read_three_at_a_time", async () => {
  const names = ["a", "b", "c", "d", "e", "f"], lists = Object.fromEntries(names.map(n => [n, listing([])]));
  const page = await open({}, "");
  page.server.lists = lists;
  page.server.holdReads = true;
  const state = { customers: names.map(id => ({ id, name: id })), brokenCustomers: [], questions: { open: [], history: [] } };
  page.followups.update(state);
  page.followups.update(state);
  assert.deepEqual(page.server.reads.map(r => r.id), ["a", "b", "c"]);
  page.server.reads[0].go();
  await tick();
  assert.deepEqual(page.server.reads.map(r => r.id), ["a", "b", "c", "d"]);
});

test("what_was_not_checked_is_said_and_the_desk_agrees", async () => {
  const source = (name, error, more) => ({ name, error, okAt: error ? null : 2000, failedSince: null, incomplete: false, ...more });
  const page = await open({ acme: listing([item(1)], { sources: [source("jira", "Jira answered (401)"), source("slack", "")], left: 2,
    boardProblems: [{ path: "/w/shop/.agent-work/board.md", error: "no table" }] }) });
  const wrong = page.root.querySelectorAll(".fail").map(e => e.textContent);
  assert.deepEqual(wrong, [
    "Jira failed Jira answered (401). Tickets may be missing or out of date. Renew the token in the Keychain, then Refresh.",
    "2 messages not judged yet They are not in the list below. The next check tries again; Refresh does it now.",
    "The board of w/shop was not read /w/shop/.agent-work/board.md · No table. Where it differs from Jira is not in the list below. Correct the file, then Refresh.",
  ]);
  assert.deepEqual(page.followups.desk(), { id: "pm:acme", name: "Acme PM", state: "present", says: "1+ wait on you" });
});

test("a_channel_switch_that_fails_goes_back", async () => {
  const page = await open({ acme: listing([], { sources: [{ name: "slack", error: "", okAt: 1, incomplete: false }],
    channels: [{ id: "C1", name: "general", on: true }] }) });
  page.server.answer = () => ({ ok: false, error: "Disk full" });
  const settings = document.getElementById("settings"), box = settings.querySelector("input");
  box.checked = false;
  box.onchange();
  await tick();
  assert.deepEqual(page.server.posts.map(p => [p.path, p.body]), [["/api/followups/channel", { customer: "acme", channel: "C1", on: false }]]);
  assert.equal(box.checked, true);
  assert.equal(settings.querySelector(".err").textContent, "Not saved: Disk full");
});

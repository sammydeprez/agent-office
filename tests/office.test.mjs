// The pure parts of the Office view: who the panel lists, and where the name tags in the room go. Made-up data.
import assert from "node:assert/strict";
import test from "node:test";

import { arrangeTags, panel, tagBoxes } from "../ui/office.js";

test("a_stopped_agent_leads_to_its_question_and_is_listed_once", () => {
  const at = (address, ticket) => ({ address, ticket });
  const q = (id, address, ask = true) => ({ id, address, ask, name: address, title: "May I?", askedAt: 1 });
  const got = panel({
    agents: [{ name: "Cora", state: "blocked", now: [at("t1", "api"), at("t9", "SHOP-1")] }, { name: "Bo", state: "working", now: [at("t2", "SHOP-2"), at("t3", "SHOP-2")] },
             { name: "Vera", state: "blocked", now: [at("t4", "SHOP-3")] }, { name: "Jules", state: "away", now: [] }],
    questions: { open: [q("a", "t1"), q("b", "t5"), q("c", "t6", false)] },
  });
  assert.deepEqual(got.working, [{ name: "Bo", text: "SHOP-2" }]);
  // a question goes by the session's name, as in the Inbox, and whoever sits in it is not listed again;
  // a session that finished without asking is not stopped
  assert.deepEqual(got.stopped.map(r => [r.name, r.id || ""]), [["t1", "a"], ["t5", "b"], ["Vera", ""]]);
  // a discussion goes by its ticket or person
  const talk = panel({ agents: [], questions: { open: [q("a", "t1"), { ...q("b", "t1"), kind: "blocked" }] }, workspaces: [{ path: "/w/shop", tickets: [{ id: "SHOP-1", title: "Faster checkout" }] }],
    discussions: [{ address: "t1", name: "discuss-shop-1", ticket: { ws: "/w/shop", id: "SHOP-1" } }] });
  assert.deepEqual(talk.stopped.map(r => [r.name, r.text]), [["SHOP-1", "Discussion: Faster checkout"], ["SHOP-1", "Discussion, needs your OK: Faster checkout"]]);
});

const AREA = { w: 402, h: 300 };
const tag = (id, x, y, more = {}) => ({ id, x, y, rank: 2, keep: true, name: [40, 14], short: 40, bubble: null, urgent: false, ...more });
const idle = (id, x, y, more = {}) => tag(id, x, y, { rank: 6, keep: false, ...more });
const boxesOf = (tags, places) => tags.flatMap(t => {
  const at = places.get(t.id);
  return tagBoxes(t, at.level, at.dx, at.dy, AREA).map(b => ({ id: t.id, ...b }));
});
function clear(tags, places) {
  const all = boxesOf(tags, places);
  for (const [i, a] of all.entries()) {
    assert.ok(a.x0 >= 0 && a.x1 <= AREA.w && a.y0 >= 0 && a.y1 <= AREA.h, `${a.id} leaves the room`);
    for (const b of all.slice(i + 1)) if (a.id !== b.id) assert.ok(a.x1 <= b.x0 || b.x1 <= a.x0 || a.y1 <= b.y0 || b.y1 <= a.y0, `${a.id} covers ${b.id}`);
  }
}

test("name_tags_move_up_or_aside_a_little_and_cover_nobody", () => {
  const tags = [tag("Bo", 200, 150, { bubble: [90, 20] }), tag("Vera", 205, 152), tag("Ivy", 196, 148), tag("Remy", 3, 4)];
  const { places } = arrangeTags(tags, AREA, new Map(), 0);
  clear(tags, places);
  assert.deepEqual(places.get("Bo"), { dx: 0, dy: 0, level: 0 });
  for (const t of tags) assert.ok(places.get(t.id).level === 0 && Math.hypot(places.get(t.id).dx, places.get(t.id).dy) < 60, t.id);
  for (const id of ["Bo", "Vera", "Ivy"]) assert.ok(places.get(id).dy <= 0, id);      // Remy is pushed down by the edge of the room
});

test("a_crowded_room_shortens_long_names_and_then_leaves_out_only_who_does_nothing", () => {
  const long = { name: [100, 14], short: 55 };
  const tags = [];
  for (let i = 0; i < 12; i++) tags.push(tag("w" + i, 180 + i * 4, 150, { ...long, bubble: [90, 20] }));
  tags.push(tag("ask", 200, 150, { rank: 0, bubble: [80, 20], urgent: true }));
  for (let i = 0; i < 20; i++) tags.push(idle("i" + i, 190 + i, 150, long));
  const { places } = arrangeTags(tags, AREA, new Map(), 0);
  clear(tags, places);
  for (const t of tags) if (t.keep) assert.ok(places.get(t.id).level < 3, t.id);
  assert.ok(places.get("ask").level < 2, "who needs you keeps the bubble");
  assert.ok(tags.some(t => places.get(t.id).level === 3), "somebody idle is left out");
  // one row of room: the long name fits only cut short, and then nothing is left for the third
  const row = { w: 100, h: 14 };
  const got = arrangeTags([tag("a", 20, 14), idle("b", 60, 14, long), idle("c", 60, 14)], row, new Map(), 0).places;
  assert.deepEqual(["a", "b", "c"].map(id => got.get(id).level), [0, 1, 3]);
});

test("a_name_tag_changes_place_only_when_needed", () => {
  const state = new Map(), a = tag("a", 200, 150), b = tag("b", 200, 150, { rank: 3 });
  const moved = arrangeTags([a, b], AREA, state, 0).places.get("b");
  assert.ok(moved.dx || moved.dy);
  // a little further apart: its own place would now do, but it stays where it is for a while
  const apart = { ...b, x: 204 };
  assert.deepEqual(arrangeTags([a, apart], AREA, state, 100).places.get("b"), moved);
  const gone = { ...b, x: 300 };
  const soon = arrangeTags([a, gone], AREA, state, 200);
  assert.deepEqual(soon.places.get("b"), moved);
  assert.equal(soon.waiting, true);
  const later = arrangeTags([a, gone], AREA, state, 2500);
  assert.deepEqual(later.places.get("b"), { dx: 0, dy: 0, level: 0 });
  assert.equal(later.waiting, false);
  // walked into again: it gives way at once
  clear([a, b], arrangeTags([a, b], AREA, state, 2600).places);
});

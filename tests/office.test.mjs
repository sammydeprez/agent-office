// The pure part of the Office view: who the panel lists as working and as stopped. Made-up data.
import assert from "node:assert/strict";
import test from "node:test";

import { panel } from "../ui/office.js";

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

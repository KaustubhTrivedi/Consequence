/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Commitment, Conversation, ConversationProposal } from "#/lib/api";
import {
	litIds,
	liveCall,
	mergeGraphs,
	pendingOffer,
	positionHeader,
} from "./position.ts";

const status = {
	scenario: "Hotel Crisis",
	status: "active" as const,
	turn: 0,
	turn_cap: 6,
};
const fallback = "Fallback";

test("the header names the Scenario and the step the shift is on", () => {
	assert.equal(positionHeader(status, fallback), "Hotel Crisis, step 1 of 6");
	assert.equal(
		positionHeader({ ...status, turn: 2 }, fallback),
		"Hotel Crisis, step 3 of 6",
	);
	// The last decision is still step 6 while the Timeline hasn't ended.
	assert.equal(
		positionHeader({ ...status, turn: 6 }, fallback),
		"Hotel Crisis, step 6 of 6",
	);
});

test("an ended shift says where it stopped, and nothing shows before the status loads", () => {
	assert.equal(
		positionHeader({ ...status, status: "ended", turn: 6 }, fallback),
		"Hotel Crisis, ended after step 6 of 6",
	);
	assert.equal(
		positionHeader({ ...status, status: "ended", turn: 4 }, fallback),
		"Hotel Crisis, ended after step 4 of 6",
	);
	assert.equal(positionHeader(undefined, fallback), null);
});

test("an older API that sends no Scenario gets the fallback name, never 'undefined'", () => {
	const { scenario: _scenario, ...older } = status;
	assert.equal(positionHeader(older, fallback), "Fallback, step 1 of 6");
	assert.equal(
		positionHeader({ ...status, scenario: "" }, fallback),
		"Fallback, step 1 of 6",
	);
});

const proposal: ConversationProposal = {
	type: "relocate_guest",
	params: { guest: "guest-lee", room: "room-303" },
	actor: "participant",
	paraphrase: "move you to Room 303",
	offer_id: "offer-1",
};
const commitment = (
	verdict: Commitment["verdict"],
	terms: Partial<Commitment> = {},
): Commitment => ({
	verdict,
	reason: "",
	type: proposal.type,
	params: proposal.params,
	actor: proposal.actor,
	paraphrase: proposal.paraphrase,
	result: null,
	sentence: null,
	...terms,
});
const open = {
	conversationId: "conv-1",
	type: "relocate_guest",
	params: { guest: "guest-lee", room: "room-303" },
	actor: "participant",
};

test("a read-back or an offer not committed to stays open", () => {
	for (const verdict of ["unsure", "not_committed", "unjudged"] as const)
		assert.deepEqual(
			pendingOffer("conv-1", {
				proposal,
				commitment: commitment(verdict),
				ended: false,
			}),
			open,
		);
	// Confirm mode has no verdict: the card is the open Proposal.
	assert.deepEqual(pendingOffer("conv-1", { proposal, ended: false }), open);
});

test("a read-back whose terms became invalid leaves nothing open, whatever the judge evaluated", () => {
	assert.equal(
		pendingOffer("conv-1", {
			proposal: null,
			commitment: commitment("unsure"),
			ended: false,
		}),
		null,
	);
});

test("after a declined read-back, the newly published Proposal is the open one, not the one judged", () => {
	const suite = {
		...proposal,
		params: { guest: "guest-lee", room: "room-501" },
	};
	assert.deepEqual(
		pendingOffer("conv-1", {
			proposal: suite,
			commitment: commitment("not_committed"),
			ended: false,
		}),
		{ ...open, params: { guest: "guest-lee", room: "room-501" } },
	);
});

test("a committed offer, a reply without one, or a call that ended leaves nothing open", () => {
	assert.equal(
		pendingOffer("conv-1", {
			proposal,
			commitment: commitment("committed"),
			ended: false,
		}),
		null,
	);
	assert.equal(pendingOffer("conv-1", { proposal: null, ended: false }), null);
	assert.equal(
		pendingOffer("conv-1", {
			proposal,
			commitment: commitment("unsure"),
			ended: true,
		}),
		null,
	);
});

const conversation = (
	id: string,
	status: Conversation["status"],
): Conversation => ({
	id,
	timeline_id: "t1",
	character: "guest-lee",
	opened_by: "participant",
	opening_reason: null,
	status,
	outcome: null,
	close_reason: null,
	recap: null,
	after_turn: 0,
	transcript: [],
});

test("the live call is a ringing one, else the call the play pane shows open", () => {
	assert.deepEqual(liveCall(conversation("c2", "ringing"), [], false), {
		id: "c2",
		character: "guest-lee",
		status: "ringing",
	});
	assert.deepEqual(
		liveCall(conversation("c1", "open"), [conversation("c1", "open")], false),
		{ id: "c1", character: "guest-lee", status: "open" },
	);
	assert.equal(liveCall(null, [], false), null);
});

test("a call the play pane closed is over while the server's last word still has it open", () => {
	// Hung up, or a reply that ended it: the card shows closed before /calls is read again.
	assert.equal(
		liveCall(conversation("c1", "open"), [conversation("c1", "closed")], false),
		null,
	);
});

test("nothing is live once the Timeline has ended, even before the call's card closes", () => {
	assert.equal(
		liveCall(conversation("c1", "open"), [conversation("c1", "open")], true),
		null,
	);
	assert.equal(liveCall(conversation("c2", "ringing"), [], true), null);
});

// A same-call relocation: the call (read from the world after the decision) already sees the new STAYS_IN
// edge, which the ripple lights only at its Direct effects stage.
const stages = [
	{ highlight: ["action-1", "conv-1", "guest-lee", "room-303"] },
	{ highlight: ["ev-1", "stays-new", "guest-lee"] },
	{ highlight: ["ev-2", "hotel"] },
];
const callIds = ["guest-lee", "room-303", "stays-new", "conv-1", "unstaged"];

test("Replay starts with the call lit but the Direct effects edge dark", () => {
	const lit = litIds(callIds, stages, 0);
	assert.ok(!lit.includes("stays-new"));
	assert.ok(!lit.includes("ev-1"));
	for (const id of ["guest-lee", "room-303", "conv-1", "unstaged", "action-1"])
		assert.ok(lit.includes(id), id);
});

test("Next stage lights the edge when its stage plays", () => {
	const lit = litIds(callIds, stages, 1);
	assert.ok(lit.includes("stays-new"));
	assert.ok(lit.includes("ev-1"));
	assert.ok(!lit.includes("hotel"));
});

test("Show all lights every stage and the whole call, each id once", () => {
	const lit = litIds(callIds, stages, stages.length - 1);
	for (const id of [...callIds, ...stages.flatMap((s) => s.highlight)])
		assert.ok(lit.includes(id), id);
	assert.equal(lit.length, new Set(lit).size);
});

test("with no decision, the call alone is lit", () => {
	assert.deepEqual(litIds(["guest-lee", "conv-1"], [], 0), [
		"guest-lee",
		"conv-1",
	]);
});

test("merged overlays keep each id once, the first part winning", () => {
	const merged = mergeGraphs(
		{
			nodes: [{ id: "conv-1", band: "Conversation", label: "Call with Lee" }],
			edges: [{ id: "conv-1:WITH", source: "conv-1", target: "guest-lee" }],
		},
		{
			nodes: [
				{ id: "conv-1", band: "Conversation", label: "other" },
				{ id: "a-1", band: "Action", label: "Move" },
			],
			edges: [
				{ id: "conv-1:WITH", source: "conv-1", target: "x" },
				{ id: "a-1:AGREED_IN", source: "a-1", target: "conv-1" },
			],
		},
	);
	assert.deepEqual(
		merged.nodes.map((n) => [n.id, n.label]),
		[
			["conv-1", "Call with Lee"],
			["a-1", "Move"],
		],
	);
	assert.deepEqual(
		merged.edges.map((e) => [e.id, e.target]),
		[
			["conv-1:WITH", "guest-lee"],
			["a-1:AGREED_IN", "conv-1"],
		],
	);
});

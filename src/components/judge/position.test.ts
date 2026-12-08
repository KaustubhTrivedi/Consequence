/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Commitment, ConversationProposal } from "#/lib/api";
import { mergeGraphs, pendingOffer, positionHeader } from "./position.ts";

const status = {
	scenario: "Hotel Crisis",
	status: "active" as const,
	turn: 0,
	turn_cap: 6,
};

test("the header names the Scenario and the step the shift is on", () => {
	assert.equal(positionHeader(status), "Hotel Crisis, step 1 of 6");
	assert.equal(
		positionHeader({ ...status, turn: 2 }),
		"Hotel Crisis, step 3 of 6",
	);
	// The last decision is still step 6 while the Timeline hasn't ended.
	assert.equal(
		positionHeader({ ...status, turn: 6 }),
		"Hotel Crisis, step 6 of 6",
	);
});

test("an ended shift says where it stopped, and nothing shows before the status loads", () => {
	assert.equal(
		positionHeader({ ...status, status: "ended", turn: 6 }),
		"Hotel Crisis, ended after step 6 of 6",
	);
	assert.equal(
		positionHeader({ ...status, status: "ended", turn: 4 }),
		"Hotel Crisis, ended after step 4 of 6",
	);
	assert.equal(positionHeader(undefined), null);
});

const proposal: ConversationProposal = {
	type: "relocate_guest",
	params: { guest: "guest-lee", room: "room-303" },
	actor: "participant",
	paraphrase: "move you to Room 303",
	offer_id: "offer-1",
};
const commitment = (verdict: Commitment["verdict"]): Commitment => ({
	verdict,
	reason: "",
	type: proposal.type,
	params: proposal.params,
	actor: proposal.actor,
	paraphrase: proposal.paraphrase,
	result: null,
	sentence: null,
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

/// <reference types="node" />
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { litIds } from "#/components/judge/position.ts";
import type { TurnRecord, WorldView } from "#/lib/api";
import {
	causalOverlay,
	exchangeFocus,
	exchangeLine,
	judgeStages,
} from "./hotel.ts";

const entity = (id: string, label: string, name: string) => ({
	id,
	label,
	props: { name },
});
const link = (id: string, type: string, source: string, target: string) => ({
	id,
	type,
	source,
	target,
});

const world: WorldView = {
	timeline_id: "t1",
	turn: 1,
	entities: [
		entity("hotel", "Hotel", "The Linden Hotel"),
		entity("policy-overtime", "Policy", "Overtime cap"),
		entity("guest-lee", "Guest", "Lee family"),
		entity("guest-vip-lead", "Guest", "Wedding party lead"),
		entity("staff-housekeeper", "Staff", "Housekeeper"),
		entity("res-202", "Reservation", "Reservation 202"),
		entity("room-202", "Room", "Room 202"),
		entity("room-203", "Room", "Room 203"),
		entity("room-303", "Room", "Room 303"),
	],
	relationships: [
		link("r1", "STAYS_IN", "guest-lee", "room-203"),
		link("r2", "HOLDS", "guest-vip-lead", "res-202"),
		link("r3", "RESERVED", "res-202", "room-202"),
		link("r4", "WORKS_AT", "staff-housekeeper", "hotel"),
		link("r5", "HAS_POLICY", "hotel", "policy-overtime"),
	],
};
const call = (character: string, status: "ringing" | "open" | "closed") => ({
	id: "conv-1",
	character,
	status,
});
const move = {
	conversationId: "conv-1",
	type: "relocate_guest",
	params: { guest: "guest-lee", room: "room-303" },
	actor: "participant",
};

test("no call, or a closed one, lights nothing", () => {
	assert.deepEqual(exchangeFocus(null, null, world), {
		nodes: [],
		edges: [],
		highlight: [],
	});
	assert.deepEqual(
		exchangeFocus(call("guest-lee", "closed"), move, world).highlight,
		[],
	);
	assert.equal(exchangeLine(undefined, null, world), "No call on the line.");
});

test("a call lights the Character, its Conversation and the room the guest is in", () => {
	const focus = exchangeFocus(call("guest-lee", "open"), null, world);
	assert.deepEqual(focus.highlight, [
		"guest-lee",
		"room-203",
		"r1",
		"conv-1",
		"conv-1:WITH",
	]);
	assert.deepEqual(
		focus.nodes.map((n) => [n.id, n.band, n.label]),
		[["conv-1", "Conversation", "Call with Lee family"]],
	);
	assert.deepEqual(
		focus.edges.map((e) => [e.source, e.label, e.target]),
		[["conv-1", "WITH", "guest-lee"]],
	);
	assert.equal(
		exchangeLine(call("guest-lee", "open"), null, world),
		"On a call with Lee family.",
	);
});

test("links are followed two hops out, so a party lead's reserved room is involved", () => {
	const focus = exchangeFocus(call("guest-vip-lead", "ringing"), null, world);
	for (const id of ["guest-vip-lead", "res-202", "room-202", "r2", "r3"])
		assert.ok(focus.highlight.includes(id), id);
	assert.equal(
		exchangeLine(call("guest-vip-lead", "ringing"), null, world),
		"Wedding party lead is calling.",
	);
});

test("the Hotel everyone links to isn't followed further", () => {
	const focus = exchangeFocus(call("staff-housekeeper", "open"), null, world);
	assert.ok(focus.highlight.includes("hotel"));
	assert.ok(!focus.highlight.includes("policy-overtime"));
	assert.ok(!focus.highlight.includes("r5"));
});

test("an open Proposal is drawn with the entities it names", () => {
	const focus = exchangeFocus(call("guest-lee", "open"), move, world);
	assert.ok(focus.highlight.includes("room-303"));
	const proposal = focus.nodes.find((n) => n.kind === "Proposal");
	assert.deepEqual(
		[proposal?.id, proposal?.band, proposal?.label],
		["proposal:conv-1", "Action", "Proposal · Move Lee family to Room 303"],
	);
	assert.deepEqual(
		focus.edges
			.filter((e) => e.source === "proposal:conv-1")
			.map((e) => [e.label, e.target]),
		[
			["offered in", "conv-1"],
			["guest", "guest-lee"],
			["room", "room-303"],
		],
	);
	for (const edge of focus.edges) assert.ok(focus.highlight.includes(edge.id));
	assert.equal(
		exchangeLine(call("guest-lee", "open"), move, world),
		"On a call with Lee family. Open proposal: Move Lee family to Room 303.",
	);
});

test("a Proposal from another call, or before the call is answered, isn't drawn", () => {
	const elsewhere = { ...move, conversationId: "conv-0" };
	for (const focus of [
		exchangeFocus(call("guest-lee", "open"), elsewhere, world),
		exchangeFocus(call("guest-lee", "ringing"), move, world),
	]) {
		assert.ok(!focus.nodes.some((n) => n.kind === "Proposal"));
		assert.ok(!focus.highlight.includes("room-303"));
	}
	assert.equal(
		exchangeLine(call("guest-lee", "open"), elsewhere, world),
		"On a call with Lee family.",
	);
});

test("a Character missing from the world still shows its call, with no WITH edge", () => {
	const focus = exchangeFocus(call("nobody", "open"), null, world);
	assert.deepEqual(focus.highlight, ["conv-1"]);
	assert.deepEqual(focus.edges, []);
});

// The API's world for a fresh Run, with the technician's burst-pipe call ringing; tests/test_judge_fixture.py
// checks it against the real seeded world.
const opening = JSON.parse(
	readFileSync(
		new URL("../../tests/fixtures/hotel-opening-world.json", import.meta.url),
		"utf8",
	),
) as {
	world: WorldView;
	opening_call: { id: string; character: string; status: "ringing" };
};

test("the technician's opening call lights the flooded rooms it is about", () => {
	const flooded = opening.world.entities
		.filter((e) => e.props.flooded === true)
		.map((e) => e.id);
	assert.deepEqual(flooded, ["room-201", "room-202", "room-203", "room-204"]);
	const focus = exchangeFocus(opening.opening_call, null, opening.world);
	for (const id of ["staff-maintenance", "hotel", ...flooded])
		assert.ok(focus.highlight.includes(id), id);
	// Rooms that aren't flooded stay dim.
	assert.ok(!focus.highlight.includes("room-301"));
});

test("another Character's call doesn't light the flooded rooms", () => {
	const focus = exchangeFocus(
		{ id: "conv-9", character: "staff-housekeeper", status: "open" },
		null,
		opening.world,
	);
	assert.ok(!focus.highlight.includes("room-201"));
});

// A relocation agreed in the call still going on: the world is read after it, so the call sees the
// new STAYS_IN edge, which the ripple shows only at Direct effects.
const moved: WorldView = {
	...world,
	turn: 2,
	relationships: [
		...world.relationships.filter((r) => r.id !== "r1"),
		link("r9", "STAYS_IN", "guest-lee", "room-303"),
	],
};
const relocation: TurnRecord = {
	number: 2,
	action: {
		id: "action-2",
		type: "relocate_guest",
		params: { guest: "guest-lee", room: "room-303" },
		input_text: null,
		actor: "participant",
		conversation_id: "conv-1",
	},
	cascade: [
		{
			id: "ev-1",
			type: "guest_relocated",
			summary: "Lee family moved to Room 303",
			cause: "action-2",
			chance: [],
			changes: [
				{
					kind: "unlink",
					entity: "guest-lee",
					property: "STAYS_IN",
					before: "room-203",
					after: undefined,
					relationship_id: "r1",
				},
				{
					kind: "link",
					entity: "guest-lee",
					property: "STAYS_IN",
					before: undefined,
					after: "room-303",
					relationship_id: "r9",
				},
			],
		},
		{
			id: "ev-2",
			type: "satisfaction_changed",
			summary: "Lee family satisfaction rose",
			cause: "ev-1",
			chance: [],
			changes: [],
		},
	],
	rejected_before: [],
	highlight: ["guest-lee", "room-303", "r9"],
};

test("Replay, Next stage and Show all keep a same-call decision's consequences in their stages", () => {
	const callOn = {
		id: "conv-1",
		character: "guest-lee",
		status: "open" as const,
	};
	const overlay = causalOverlay(relocation, callOn, moved);
	const stages = judgeStages(relocation, overlay, moved);
	assert.deepEqual(
		stages.map((s) => s.label),
		["Decision", "Direct effects", "Knock-on effects"],
	);
	const call = exchangeFocus(callOn, null, moved).highlight;
	assert.ok(call.includes("r9"), "the call alone would light the new edge");

	// Replay (stage 1): the call stays lit, the new edge and the Events wait for their stages.
	const replay = litIds(call, stages, 0);
	for (const id of [
		"guest-lee",
		"room-303",
		"conv-1",
		"conv-1:WITH",
		"action-2",
	])
		assert.ok(replay.includes(id), id);
	for (const id of ["r9", "ev-1", "ev-2"]) assert.ok(!replay.includes(id), id);

	// Next stage: Direct effects light the edge.
	const next = litIds(call, stages, 1);
	assert.ok(next.includes("r9"));
	assert.ok(next.includes("ev-1"));
	assert.ok(!next.includes("ev-2"));

	// Show all: everything, the call included.
	const all = litIds(call, stages, stages.length - 1);
	for (const id of [...call, ...stages.flatMap((s) => s.highlight)])
		assert.ok(all.includes(id), id);
});

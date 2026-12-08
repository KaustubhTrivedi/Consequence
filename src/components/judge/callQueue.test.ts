/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { QueueEntry } from "#/lib/callQueue";
import {
	CALLS_REFETCHES_PER_GAP,
	callsAtTurn,
	callsBehind,
	litWithQueue,
	nextCallsRefetch,
	queueCaption,
	queueIds,
} from "./callQueue.ts";

const entry = (
	uid: string,
	name: string,
	status: "ringing" | "held",
	impatience: number,
): QueueEntry => ({
	uid,
	name,
	opening_reason: null,
	conversation_id: `conv-${uid}`,
	status,
	since_turn: 0,
	impatience,
});

const LEES = entry("guest-lee", "Lee family", "ringing", 3);
const TECHNICIAN = entry(
	"staff-maintenance",
	"Maintenance technician",
	"held",
	1,
);

test("the waiting callers the graph draws are lit by their Character entity", () => {
	const drawn = new Set(["guest-lee", "staff-maintenance", "room-203"]);
	assert.deepEqual(queueIds([LEES, TECHNICIAN], drawn), [
		"guest-lee",
		"staff-maintenance",
	]);
	assert.deepEqual(queueIds([LEES], new Set()), []);
});

test("a waiting caller stays lit beside the ripple, but never ahead of the stage that lights its consequence", () => {
	const stages = [
		{ highlight: ["act-3", "room-303"] },
		{ highlight: ["ev-1"] },
		// The Lees' impatience Event lights them at the knock-on stage.
		{ highlight: ["ev-2", "guest-lee"] },
	];
	const callers = ["guest-lee", "staff-maintenance"];
	// The decision stage: the technician (on hold) is lit; the Lees wait dark for their own stage.
	assert.deepEqual(litWithQueue(stages, 0, callers), [
		"act-3",
		"room-303",
		"staff-maintenance",
	]);
	// Their stage plays: they light with it.
	assert.deepEqual(litWithQueue(stages, 2, callers), [
		"act-3",
		"room-303",
		"ev-1",
		"ev-2",
		"guest-lee",
		"staff-maintenance",
	]);
	// No decision yet: only the callers are lit.
	assert.deepEqual(litWithQueue([], -1, callers), callers);
});

test("the caption says who has been kept waiting and for how long", () => {
	assert.equal(queueCaption([], 10), null);
	assert.equal(
		queueCaption([LEES, TECHNICIAN], 10),
		"Kept waiting: Lee family 30 min, Maintenance technician on hold 10 min",
	);
	assert.equal(
		queueCaption(
			[entry("guest-vip-lead", "Wedding party lead", "ringing", 0)],
			10,
		),
		"Kept waiting: Wedding party lead, just now",
	);
});

test("the queue shows only when it was read at the Turn the graph shows", () => {
	const read = { turn: 4, waiting: [LEES] };
	assert.equal(callsAtTurn(read, 4), read);
	// The calls landed a Turn ahead of the graph (or behind it): nothing until the two agree.
	assert.equal(callsAtTurn(read, 3), null);
	assert.equal(callsAtTurn({ ...read, turn: 3 }, 4), null);
	assert.equal(callsAtTurn(read, undefined), null);
	assert.equal(callsAtTurn(undefined, 4), null);
	// An older server sends no Turn: taken as it is.
	const old: { turn?: number; waiting: QueueEntry[] } = { waiting: [LEES] };
	assert.equal(callsAtTurn(old, 4), old);
});

test("a queue read before the Turn the graph shows is read again; one ahead waits for the graph", () => {
	assert.equal(callsBehind(3, 4), true);
	assert.equal(callsBehind(4, 4), false);
	assert.equal(callsBehind(5, 4), false);
	assert.equal(callsBehind(undefined, 4), false);
	assert.equal(callsBehind(3, undefined), false);
});

test("a queue behind the graph is read again a bounded number of times, and never while it is failing", () => {
	const behind = { callsTurn: 3, shownTurn: 4, fetching: false, failed: false };
	let last = null;
	let reads = 0;
	// The outage case: every read returns the old Turn again (or fails and keeps the old data).
	for (let i = 0; i < 10; i++) {
		const next = nextCallsRefetch(last, behind);
		if (!next) break;
		last = next;
		reads++;
	}
	assert.equal(reads, CALLS_REFETCHES_PER_GAP);
	assert.equal(nextCallsRefetch(null, { ...behind, failed: true }), null);
	assert.equal(nextCallsRefetch(null, { ...behind, fetching: true }), null);
	// A new gap (the graph moved on) gets its own reads.
	assert.deepEqual(nextCallsRefetch(last, { ...behind, shownTurn: 5 }), {
		gap: "3:5",
		attempts: 1,
	});
	assert.equal(nextCallsRefetch(null, { ...behind, callsTurn: 4 }), null);
});

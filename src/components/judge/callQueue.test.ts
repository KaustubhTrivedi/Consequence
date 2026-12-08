/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { QueueEntry } from "#/lib/callQueue";
import { litWithQueue, queueCaption, queueIds } from "./callQueue.ts";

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

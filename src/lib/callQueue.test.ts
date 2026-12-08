/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { WaitingCharacter } from "#/lib/api";
import { CallPing, type PingContext } from "./callPing.ts";
import {
	arrivalAnnouncement,
	CallArrivals,
	focusFirstConnected,
	focusOnceQueueShows,
	MUTE_KEY,
	queueEntries,
	queueSummary,
	readMuted,
	shouldPing,
	waitedText,
	writeMuted,
} from "./callQueue.ts";

function caller(
	uid: string,
	name: string,
	status: "ringing" | "held" = "ringing",
	impatience = 0,
): WaitingCharacter {
	return {
		uid,
		name,
		opening_reason: status === "ringing" ? `${name} needs you` : null,
		conversation_id: `conv-${uid}`,
		status,
		since_turn: 0,
		impatience,
	};
}

const LEES = caller("guest-lee", "Lee family", "ringing", 2);
const LEAD = caller("guest-vip-lead", "Wedding party lead");
const TECHNICIAN = caller(
	"staff-maintenance",
	"Maintenance technician",
	"held",
	1,
);

test("the queue lists ringing callers in priority order, then calls on hold, and nothing once the shift ends", () => {
	const calls = { waiting: [LEES, LEAD], held: [TECHNICIAN] };
	assert.deepEqual(
		queueEntries(calls).map((e) => e.uid),
		["guest-lee", "guest-vip-lead", "staff-maintenance"],
	);
	assert.deepEqual(queueEntries({ waiting: [LEES] }), [LEES]); // an older server sends no `held`
	assert.deepEqual(queueEntries(calls, true), []);
	assert.deepEqual(queueEntries(undefined), []);
});

test("the indicator names who is calling and counts everyone waiting, ringing or on hold", () => {
	assert.equal(queueSummary([]), null);
	assert.deepEqual(queueSummary([LEES, LEAD, TECHNICIAN]), {
		who: "Lee family",
		calling: true,
		count: 3,
		label: "Lee family is calling. 3 calls waiting.",
	});
	// Only a held call: it is named as on hold, not as calling.
	assert.deepEqual(queueSummary([TECHNICIAN]), {
		who: "Maintenance technician",
		calling: false,
		count: 1,
		label: "Maintenance technician is on hold. 1 call waiting.",
	});
	// A held call listed first still lets the ringing caller lead.
	assert.equal(queueSummary([TECHNICIAN, LEAD])?.who, "Wedding party lead");
});

test("how long a caller waited reads from the world's impatience count", () => {
	assert.equal(waitedText(LEAD, 10), "just rang");
	assert.equal(waitedText(LEES, 10), "waiting 20 min");
	assert.equal(waitedText(TECHNICIAN, 10), "on hold, kept waiting 10 min");
	assert.equal(waitedText({ ...TECHNICIAN, impatience: 0 }, 10), "on hold");
});

test("each new caller is announced exactly once, however often the calls are re-read", () => {
	const arrivals = new CallArrivals();
	const ringing = [
		{ id: "conv-1", name: "Maintenance technician" },
		{ id: "conv-2", name: "Lee family" },
	];
	// The first read: both ring at once (one on the stage, one waiting behind it), in one announcement.
	const first = arrivals.arrive(ringing);
	assert.equal(
		arrivalAnnouncement(first, 1),
		"Maintenance technician and Lee family are calling. 1 call waiting.",
	);
	// Polls and re-renders with the same callers announce nothing.
	for (let i = 0; i < 5; i++) {
		assert.deepEqual(arrivals.arrive(ringing), []);
		assert.equal(arrivalAnnouncement(arrivals.arrive(ringing), 1), null);
	}
	// The technician is answered (no longer ringing) and the lead rings mid-call: only the lead is new.
	const lead = arrivals.arrive([
		{ id: "conv-2", name: "Lee family" },
		{ id: "conv-3", name: "Wedding party lead" },
	]);
	assert.deepEqual(lead, [{ id: "conv-3", name: "Wedding party lead" }]);
	assert.equal(
		arrivalAnnouncement(lead, 2),
		"Wedding party lead is calling. 2 calls waiting.",
	);
	// Going on hold and coming back is not a new call, nor is a caller seen ringing before reappearing.
	assert.deepEqual(
		arrivals.arrive([{ id: "conv-3", name: "Wedding party lead" }]),
		[],
	);
	// A lone caller ringing on the stage, with nobody else waiting, is announced without a count.
	assert.equal(
		arrivalAnnouncement([{ name: "Housekeeper" }], 0),
		"Housekeeper is calling.",
	);
});

test("the ping sounds only after audio is unlocked by a gesture, and never while muted", () => {
	assert.equal(
		shouldPing({ unlocked: false, muted: false, arrivals: 1 }),
		false,
	);
	assert.equal(shouldPing({ unlocked: true, muted: true, arrivals: 1 }), false);
	assert.equal(
		shouldPing({ unlocked: true, muted: false, arrivals: 0 }),
		false,
	);
	assert.equal(shouldPing({ unlocked: true, muted: false, arrivals: 2 }), true);
});

function fakeContext(resume: () => Promise<void> = async () => {}) {
	const started: number[] = [];
	const context = {
		state: "suspended",
		currentTime: 1,
		destination: {},
		async resume() {
			await resume();
			context.state = "running";
		},
		createOscillator() {
			return {
				type: "",
				frequency: { setValueAtTime: () => undefined },
				connect: () => undefined,
				start: (when: number) => started.push(when),
				stop: () => undefined,
			};
		},
		createGain() {
			return {
				gain: {
					setValueAtTime: () => undefined,
					exponentialRampToValueAtTime: () => undefined,
				},
				connect: () => undefined,
			};
		},
	};
	return { context: context as PingContext & { state: string }, started };
}

test("the ping stays silent until a gesture unlocks audio, then plays its two tones", async () => {
	const { context, started } = fakeContext();
	let created = 0;
	const ping = new CallPing(() => {
		created += 1;
		return context;
	});
	// Before any gesture: no audio context is even created, and nothing plays.
	assert.equal(ping.play(), false);
	assert.equal(created, 0);

	await ping.unlock();
	assert.equal(ping.unlocked, true);
	assert.equal(ping.play(), true);
	assert.equal(started.length, 2);
	// Unlocking again reuses the one context.
	await ping.unlock();
	assert.equal(created, 1);
});

test("a browser that still blocks audio after a gesture keeps the ping silent", async () => {
	const { context, started } = fakeContext(() =>
		Promise.reject(new Error("NotAllowedError")),
	);
	const ping = new CallPing(() => context);
	await ping.unlock();
	assert.equal(ping.unlocked, false);
	assert.equal(ping.play(), false);
	assert.equal(started.length, 0);
	// No Web Audio at all: unlocking is harmless and nothing plays.
	const none = new CallPing(() => undefined);
	await none.unlock();
	assert.equal(none.play(), false);
});

test("the mute switch is kept in storage, and blocked storage never breaks it", () => {
	const kept = new Map<string, string>();
	const storage = {
		getItem: (key: string) => kept.get(key) ?? null,
		setItem: (key: string, value: string) => void kept.set(key, value),
	};
	assert.equal(readMuted(storage), false);
	writeMuted(storage, true);
	assert.equal(kept.get(MUTE_KEY), "1");
	assert.equal(readMuted(storage), true);
	writeMuted(storage, false);
	assert.equal(readMuted(storage), false);

	const blocked = {
		getItem: () => {
			throw new Error("SecurityError");
		},
		setItem: () => {
			throw new Error("QuotaExceededError");
		},
	};
	assert.equal(readMuted(blocked), false);
	assert.doesNotThrow(() => writeMuted(blocked, true));
	assert.equal(readMuted(undefined), false);
});

test("a context the browser suspended after unlocking resumes on the next gesture", async () => {
	const { context, started } = fakeContext();
	const ping = new CallPing(() => context);
	await ping.unlock();
	assert.equal(ping.play(), true);
	// The tab was backgrounded: the browser suspended the audio context.
	context.state = "suspended";
	assert.equal(ping.unlocked, false);
	assert.equal(ping.play(), false);
	// The next click or key press resumes it, and the ping sounds again.
	await ping.unlock();
	assert.equal(ping.unlocked, true);
	assert.equal(ping.play(), true);
	assert.equal(started.length, 4);
});

test("after a failed switch focus returns to the indicator, or to the play column once the indicator is gone", () => {
	const focused: string[] = [];
	const target = (name: string, isConnected: boolean) => ({
		isConnected,
		focus: () => focused.push(name),
	});
	focusFirstConnected(target("indicator", true), target("play column", true));
	// The last caller withdrew (the switch got a 409): the refresh removed the indicator.
	focusFirstConnected(target("indicator", false), target("play column", true));
	focusFirstConnected(null, target("play column", true));
	assert.deepEqual(focused, ["indicator", "play column", "play column"]);
	assert.equal(focusFirstConnected(target("gone", false), undefined), null);
});

test("after a failed switch focus waits for the switch's own refresh to render, not any later read", () => {
	const focused: string[] = [];
	const indicator = {
		isConnected: true,
		focus: () => focused.push("indicator"),
	};
	const column = {
		isConnected: true,
		focus: () => focused.push("play column"),
	};
	// The switch began with the queue read at 100 and failed; its own refresh landed in the cache at 200.
	const refreshedAt = 200;
	// Not rendered yet: nothing moves.
	assert.equal(focusOnceQueueShows(refreshedAt, 100, indicator, column), false);
	// An unrelated read (at 150) rendered first, with the indicator still on the page: still nothing moves.
	assert.equal(focusOnceQueueShows(refreshedAt, 150, indicator, column), false);
	assert.deepEqual(focused, []);
	// The switch's own refresh rendered and removed the indicator (its last caller withdrew): the play column.
	indicator.isConnected = false;
	assert.equal(focusOnceQueueShows(refreshedAt, 200, indicator, column), true);
	assert.deepEqual(focused, ["play column"]);
	assert.equal(focusOnceQueueShows(null, 300, indicator, column), false);
});

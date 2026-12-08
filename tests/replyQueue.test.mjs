import assert from "node:assert/strict";
import { test } from "node:test";
import { ReplyQueue } from "../src/lib/replyQueue.ts";

test("the next character waits for the previous character's goodbye", async () => {
	const queue = new ReplyQueue();
	const goodbye = Promise.withResolvers();
	const played = [];
	const first = queue.enqueue(async () => {
		played.push("goodbye");
		await goodbye.promise;
	});
	const second = queue.enqueue(async () => {
		played.push("greeting");
	});

	assert.deepEqual(played, ["goodbye"]);
	goodbye.resolve();
	await Promise.all([first, second]);
	assert.deepEqual(played, ["goodbye", "greeting"]);
});

test("idle replay starts in the caller's click handler", async () => {
	const queue = new ReplyQueue();
	await queue.enqueue(async () => {});

	let started = false;
	const replay = queue.enqueue(async () => {
		started = true;
	});

	assert.equal(started, true);
	await replay;
});

test("barge-in cancels active, queued, and late replies from before the interrupt", async () => {
	const queue = new ReplyQueue();
	const oldTurn = queue.signal;
	const playing = Promise.withResolvers();
	const played = [];
	const first = queue.enqueue(() => {
		played.push("speaking");
		oldTurn.addEventListener("abort", () => played.push("stopped"));
		return playing.promise;
	});
	const queued = queue.enqueue(async () => {
		played.push("queued");
	});

	await Promise.resolve();
	queue.interrupt();
	const late = queue.enqueue(async () => {
		played.push("late");
	}, oldTurn);
	await queue.enqueue(async () => {
		played.push("new reply");
	});
	playing.resolve();
	await Promise.all([first, queued, late]);
	assert.deepEqual(played, ["speaking", "stopped", "new reply"]);
});

test("switching calls stops the held call's voice and drops its late reply", async () => {
	const queue = new ReplyQueue();
	// Call A's exchange starts: its reply is tied to the turn it began in.
	const callA = queue.signal;
	const speaking = Promise.withResolvers();
	const played = [];
	const greeting = queue.enqueue(() => {
		played.push("A speaking");
		callA.addEventListener("abort", () => played.push("A stopped"));
		return speaking.promise;
	}, callA);

	await Promise.resolve();
	// The trainee jumps to call B: A goes on hold and its voice stops at once.
	queue.interrupt();
	const callB = queue.signal;
	// A's next reply lands after the switch (its request was in flight): it never plays.
	const late = queue.enqueue(async () => {
		played.push("A late reply");
	}, callA);
	await queue.enqueue(async () => {
		played.push("B reply");
	}, callB);
	speaking.resolve();
	await Promise.all([greeting, late]);

	assert.deepEqual(played, ["A speaking", "A stopped", "B reply"]);
	assert.equal(callB.aborted, false);
});

test("during a handoff the call being left can't start a reply or a replay, even on the new turn's signal", async () => {
	const queue = new ReplyQueue();
	const played = [];
	// The trainee switches away from A while its card still shows (the refresh hasn't landed).
	queue.leave("A");
	assert.equal(queue.isAway("A"), true);
	// A's card asks to replay its last reply: it takes the queue's current signal, which the switch didn't abort.
	await queue.enqueue(async () => played.push("A replay"), queue.signal, "A");
	// A reply for A that was in flight lands, on the new signal too: refused.
	await queue.enqueue(async () => played.push("A reply"), queue.signal, "A");
	// B, the call switched to, plays.
	await queue.enqueue(async () => played.push("B reply"), queue.signal, "B");
	assert.deepEqual(played, ["B reply"]);

	// A is resumed later: it is the active call again and plays.
	queue.activate("A");
	assert.equal(queue.isAway("A"), false);
	await queue.enqueue(async () => played.push("A after resume"), queue.signal, "A");
	assert.deepEqual(played, ["B reply", "A after resume"]);
});

test("leaving a call stops the reply it is playing, and a replay queued behind it never starts", async () => {
	const queue = new ReplyQueue();
	const speaking = Promise.withResolvers();
	const played = [];
	const turn = queue.signal;
	const first = queue.enqueue(() => {
		played.push("A speaking");
		turn.addEventListener("abort", () => played.push("A stopped"));
		return speaking.promise;
	}, turn, "A");
	// A replay of A queued behind its reply, under the newest signal of the old turn.
	const replay = queue.enqueue(async () => played.push("A replay"), turn, "A");
	await Promise.resolve();
	queue.leave("A");
	speaking.resolve();
	await Promise.all([first, replay]);
	assert.deepEqual(played, ["A speaking", "A stopped"]);
});

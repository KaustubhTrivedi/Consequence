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

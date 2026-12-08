/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import { ReplyQueue } from "#/lib/replyQueue";
import {
	inputGate,
	retryUnsent,
	scriptFinished,
	takesInput,
	unsettledAgreement,
} from "./callProgress.ts";

const LEES = "guest-lee";
const asked = { speaker: "participant" };
const offered = { speaker: LEES, agreement: "offered" as const };
const agreed = { speaker: LEES, agreement: "agreed" as const };

test("the last scripted agreement is unsettled only while its line is the last and still offered", () => {
	assert.equal(unsettledAgreement([asked, offered], LEES), true);
	assert.equal(unsettledAgreement([asked, agreed], LEES), false);
	assert.equal(
		unsettledAgreement([asked, offered, asked, { speaker: LEES }], LEES),
		false,
	);
	assert.equal(unsettledAgreement([], LEES), false);
});

test("a script with nothing left to play is finished only once its last agreement is settled", () => {
	// The last step's confirmation failed: Next stays available to settle it, even with nothing left to play.
	assert.equal(
		scriptFinished({
			remaining: 0,
			stopped: null,
			transcript: [asked, offered],
			character: LEES,
		}),
		false,
	);
	assert.equal(
		scriptFinished({
			remaining: 0,
			stopped: null,
			transcript: [asked, agreed],
			character: LEES,
		}),
		true,
	);
	assert.equal(
		scriptFinished({
			remaining: 1,
			stopped: null,
			transcript: [asked, agreed],
			character: LEES,
		}),
		false,
	);
	// The server says the script is played in full: finished, whatever the card last saw.
	assert.equal(
		scriptFinished({
			remaining: null,
			stopped: "exhausted",
			transcript: [],
			character: LEES,
		}),
		true,
	);
	// A transient failure is not the end.
	assert.equal(
		scriptFinished({
			remaining: 0,
			stopped: "stale",
			transcript: [asked, offered],
			character: LEES,
		}),
		false,
	);
});

test("a card being switched away from takes no typing, sending or microphone", () => {
	assert.equal(takesInput({ closed: false, leaving: false }), true);
	assert.equal(takesInput({ closed: false, leaving: true }), false);
	assert.equal(takesInput({ closed: true, leaving: false }), false);
});

test("a retry that was awaiting the model sends nothing if a switch began meanwhile", async () => {
	const sent: string[] = [];
	let leaving = false;
	const deps = {
		recheck: async () => {
			leaving = true; // the trainee switched calls while the capabilities were being read
			return true;
		},
		takesInput: () => takesInput({ closed: false, leaving }),
		send: (line: string) => sent.push(line),
	};
	assert.equal(await retryUnsent("Hello?", deps), false);
	leaving = false;
	assert.equal(
		await retryUnsent("Hello?", { ...deps, recheck: async () => true }),
		true,
	);
	assert.equal(
		await retryUnsent("Hello?", { ...deps, recheck: async () => false }),
		false,
	);
	assert.deepEqual(sent, ["Hello?"]);
});

test("a retry resuming after the switch started, before React rendered the handoff, sends nothing", async () => {
	const queue = new ReplyQueue();
	const sent: string[] = [];
	// As of the last render the card still takes input: the handoff hasn't rendered.
	const rendered = { current: takesInput({ closed: false, leaving: false }) };
	const gate = inputGate(rendered, queue, "call-lees");
	const deps = {
		// The trainee switches while the capabilities are re-read: the switch marks the call away synchronously.
		recheck: async () => {
			queue.leave("call-lees");
			return true;
		},
		takesInput: gate,
		send: (line: string) => sent.push(line),
	};
	assert.equal(await retryUnsent("Hello?", deps), false);
	assert.deepEqual(sent, []);
	// The switch failed: the call is active again, and a retry sends.
	queue.activate("call-lees");
	assert.equal(
		await retryUnsent("Hello?", { ...deps, recheck: async () => true }),
		true,
	);
	assert.deepEqual(sent, ["Hello?"]);
});

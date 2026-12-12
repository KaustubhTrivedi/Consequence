/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import { talkButton } from "./talkButton.ts";

test("one tap starts talking and the next tap sends", () => {
	assert.deepEqual(
		talkButton({ phase: "ready", speaking: false, busy: false }),
		{ label: "Tap to talk", action: "start" },
	);
	assert.deepEqual(
		talkButton({ phase: "talking", speaking: false, busy: false }),
		{ label: "Tap to send", action: "send" },
	);
	assert.deepEqual(
		talkButton({ phase: "sending", speaking: false, busy: false }),
		{ label: "Sending…", action: null },
	);
});

test("tapping while the Character speaks interrupts it", () => {
	assert.deepEqual(
		talkButton({ phase: "ready", speaking: true, busy: false }),
		{
			label: "Tap to interrupt",
			action: "start",
		},
	);
});

test("the button waits while the last line is still being answered", () => {
	assert.equal(
		talkButton({ phase: "ready", speaking: false, busy: true }).action,
		null,
	);
	assert.equal(
		talkButton({ phase: "enabling", speaking: false, busy: false }).action,
		null,
	);
});

test("a take in progress can always be sent, even if a reply is still pending", () => {
	assert.equal(
		talkButton({ phase: "talking", speaking: false, busy: true }).action,
		"send",
	);
});

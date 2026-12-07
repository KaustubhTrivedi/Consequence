import assert from "node:assert/strict";
import { test } from "node:test";
import type { History, TurnRecord, WorldView } from "#/lib/api";
import { matchJudgeSnapshot, snapshotRetryTarget } from "./judgeSnapshot.ts";

const world: WorldView = {
	timeline_id: "shift-1",
	turn: 0,
	entities: [],
	relationships: [],
};
const history: History = {
	timeline_id: "shift-1",
	turns: [],
	rejected_after: [],
};
const turn: TurnRecord = {
	number: 1,
	action: {
		id: "action-1",
		type: "relocate_guest",
		params: {},
		input_text: null,
		actor: "participant",
		conversation_id: null,
	},
	cascade: [],
	highlight: [],
	rejected_before: [],
};

test("accepts Turn 0 and matching committed Turns", () => {
	assert.deepEqual(matchJudgeSnapshot("shift-1", world, history), {
		world,
		turns: [],
	});
	const committed = { ...world, turn: 1 };
	assert.deepEqual(
		matchJudgeSnapshot("shift-1", committed, { ...history, turns: [turn] }),
		{
			world: committed,
			turns: [turn],
		},
	);
});

test("rejects a missing response or a Turn mismatch in either direction", () => {
	assert.equal(matchJudgeSnapshot("shift-1", undefined, history), null);
	assert.equal(matchJudgeSnapshot("shift-1", world, undefined), null);
	assert.equal(
		matchJudgeSnapshot("shift-1", world, { ...history, turns: [turn] }),
		null,
	);
	assert.equal(
		matchJudgeSnapshot("shift-1", { ...world, turn: 1 }, history),
		null,
	);
});

test("rejects snapshots from another Timeline even when the Turn matches", () => {
	assert.equal(matchJudgeSnapshot("shift-2", world, history), null);
	assert.equal(
		matchJudgeSnapshot(
			"shift-2",
			{ ...world, timeline_id: "shift-2" },
			history,
		),
		null,
	);
	assert.equal(
		matchJudgeSnapshot("shift-2", world, {
			...history,
			timeline_id: "shift-2",
		}),
		null,
	);
});

test("refreshes the lagging response for at most ten attempts", () => {
	for (let attempts = 0; attempts < 10; attempts += 1) {
		assert.equal(snapshotRetryTarget(1, 2, attempts), "world");
		assert.equal(snapshotRetryTarget(2, 1, attempts), "history");
	}
	assert.equal(snapshotRetryTarget(1, 2, 10), null);
	assert.equal(snapshotRetryTarget(2, 1, 11), null);
	assert.equal(snapshotRetryTarget(1, 2, 0), "world");
});

test("refreshes both responses if a mismatched pair has no identifiable lagging Turn", () => {
	assert.equal(snapshotRetryTarget(undefined, 2, 0), "both");
	assert.equal(snapshotRetryTarget(2, 2, 0), "both");
	assert.equal(snapshotRetryTarget(undefined, 2, 10), null);
});

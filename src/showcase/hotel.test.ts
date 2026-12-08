/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { CascadeEvent, TurnRecord, WorldView } from "#/lib/api";
import { causalOverlay, hotelClock, judgeStages } from "./hotel.ts";

const emptyWorld: WorldView = {
	timeline_id: "shift",
	turn: 6,
	entities: [],
	relationships: [],
};

const hold: WorldView = {
	...emptyWorld,
	entities: [
		{ id: "hotel", label: "Hotel", props: { checkin_deadline: 80 } },
		{ id: "res-202", label: "Reservation", props: { checkin_waiting: true } },
	],
};

test("the clock shows arrival, then a deadline only for a current check-in hold", () => {
	assert.equal(
		hotelClock({ status: "active", sim_time: 50, turn: 5 }, emptyWorld),
		"The wedding party arrives in 10 min",
	);
	assert.equal(
		hotelClock({ status: "ended", sim_time: 60, turn: 6 }, emptyWorld),
		"The wedding party has arrived",
	);
	assert.equal(
		hotelClock({ status: "active", sim_time: 60, turn: 6 }, hold),
		"Check-in closes in 20 min",
	);
	assert.equal(
		hotelClock(
			{ status: "active", sim_time: 70, turn: 7 },
			{ ...hold, turn: 7 },
		),
		"Check-in closes in 10 min",
	);
	assert.equal(
		hotelClock({ status: "active", sim_time: 70, turn: 7 }, hold),
		"The wedding party has arrived",
	);
	assert.equal(
		hotelClock(
			{ status: "ended", sim_time: 80, turn: 8 },
			{ ...hold, turn: 8 },
		),
		"The wedding party has arrived",
	);
});

test("the judge ripple highlights the earlier promise alongside the delay at its clock depth", () => {
	const event = (id: string, type: string, cause: string): CascadeEvent => ({
		id,
		type,
		cause,
		summary: type,
		changes: [],
		chance: [],
	});
	const delay = {
		...event("delay", "vip_checkin_delayed", "tick"),
		origin: { id: "promise", summary: "The wedding lead accepted Suite 501" },
	};
	const turn: TurnRecord = {
		number: 7,
		action: {
			id: "action",
			type: "override_policy",
			params: { policy: "policy-overtime" },
			input_text: null,
			actor: "participant",
			conversation_id: null,
		},
		rejected_before: [],
		highlight: [],
		cascade: [
			event("tick", "clock_advanced", "action"),
			delay,
			event("loss", "satisfaction_changed", "delay"),
		],
	};
	const overlay = causalOverlay(turn, null, emptyWorld);
	assert.deepEqual(
		overlay.edges.map((edge) => [edge.source, edge.label, edge.target]),
		[
			["tick", "CAUSED_BY", "action"],
			["delay", "CAUSED_BY", "tick"],
			["delay", "ORIGINATED_IN", "promise"],
			["loss", "CAUSED_BY", "delay"],
		],
	);
	assert.equal(overlay.nodes.filter((node) => node.id === "promise").length, 1);
	const stages = judgeStages(turn, overlay, emptyWorld);
	assert.deepEqual(
		stages.map((stage) => stage.events.map(({ id }) => id)),
		[[], ["tick"], ["delay"], ["loss"]],
	);
	assert.equal(
		stages.slice(0, 2).some((stage) => stage.highlight.includes("promise")),
		false,
	);
	assert.ok(stages[2].highlight.includes("promise"));
	assert.ok(stages[2].highlight.includes("delay:ORIGINATED_IN"));
});

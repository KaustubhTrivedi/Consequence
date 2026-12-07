/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";
import type {
	AppliedChange,
	CascadeEvent,
	EntityView,
	TurnRecord,
	WorldView,
} from "#/lib/api";
import {
	decisionImpact,
	isQuiet,
	signed,
	undoTurn,
	worldReflects,
} from "./decisionImpact.ts";

// A small hotel: one flooded room with the Lee family still in it, two free rooms, a housekeeper.
function room(number: number, flooded = false): EntityView {
	return {
		id: `room-${number}`,
		label: "Room",
		props: {
			name: `Room ${number}`,
			number,
			flooded,
			in_service: !flooded,
		},
	};
}

const START: WorldView = {
	timeline_id: "t1",
	entities: [
		{
			id: "hotel",
			label: "Hotel",
			props: { name: "The Linden Hotel", budget: 5000, reputation: 70 },
		},
		room(203, true),
		room(301),
		room(501),
		{
			id: "guest-lee",
			label: "Guest",
			props: { name: "Lee family", satisfaction: 70 },
		},
		{
			id: "staff-housekeeper",
			label: "Staff",
			props: { name: "Housekeeper", fatigue: 0 },
		},
	],
	relationships: [
		{ id: "r1", type: "STAYS_IN", source: "guest-lee", target: "room-203" },
	],
};

const set = (
	entity: string,
	property: string,
	before: number,
	after: number,
): AppliedChange => ({
	kind: "set",
	entity,
	property,
	before,
	after,
	relationship_id: null,
});

let eventCount = 0;
function event(
	type: string,
	summary: string,
	changes: AppliedChange[] = [],
): CascadeEvent {
	eventCount += 1;
	return {
		id: `e${eventCount}`,
		type,
		summary,
		cause: "a",
		changes,
		chance: [],
	};
}

const clock = () =>
	event("clock_advanced", "The clock advanced 10 minutes to T+10 min");

function turn(number: number, cascade: CascadeEvent[]): TurnRecord {
	return {
		number,
		action: {
			id: `a${number}`,
			type: "relocate_guest",
			params: {},
			input_text: null,
			actor: "participant",
			conversation_id: null,
		},
		cascade,
		rejected_before: [],
		highlight: [],
	};
}

/** Applies a Turn's changes forward, as the engine would, so fixtures stay consistent. */
function apply(world: WorldView, t: TurnRecord): WorldView {
	const entities = world.entities.map((e) => ({ ...e, props: { ...e.props } }));
	let relationships = [...world.relationships];
	for (const c of t.cascade.flatMap((e) => e.changes)) {
		if (c.kind === "set") {
			const entity = entities.find((e) => e.id === c.entity);
			if (entity && c.after !== undefined) entity.props[c.property] = c.after;
		} else if (c.kind === "link")
			relationships.push({
				id: c.relationship_id ?? `${c.entity}-${c.after}`,
				type: c.property,
				source: c.entity,
				target: String(c.after),
			});
		else
			relationships = relationships.filter(
				(r) =>
					!(
						r.type === c.property &&
						r.source === c.entity &&
						r.target === c.before
					),
			);
	}
	return { ...world, entities, relationships };
}

// Move the Lee family out of the flooded room into 301, with compensation.
const relocation = turn(1, [
	event("guest_relocated", "Lee family moved to Room 301", [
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
			after: "room-301",
			relationship_id: "r2",
		},
		set("guest-lee", "satisfaction", 70, 60),
	]),
	event("compensation_paid", "Paid 1,200 compensation", [
		set("hotel", "budget", 5000, 3800),
		set("guest-lee", "satisfaction", 60, 65),
	]),
	clock(),
]);

describe("decisionImpact", () => {
	test("says what happened and how the numbers moved", () => {
		const world = apply(START, relocation);
		const impact = decisionImpact("a1", [relocation], world);
		assert.ok(impact);
		assert.equal(impact.turn, 1);
		assert.equal(impact.happened, "Lee family moved to Room 301");
		assert.deepEqual(
			impact.facts.map((f) => [f.label, f.from, f.to, f.change]),
			[
				["Budget", "5,000", "3,800", "−1,200"],
				["Rooms free to offer", "2", "1", "−1"],
				["Guests stranded", "1", "0", "−1"],
			],
		);
		// Satisfaction went 70 → 60 → 65 within the Turn: one line, first value to last.
		assert.deepEqual(
			impact.people.map((p) => [p.label, p.from, p.to, p.change]),
			[["Lee family satisfaction", "70", "65", "−5"]],
		);
		assert.equal(isQuiet(impact), false);
	});

	test("a decision that moved nothing but the clock is quiet", () => {
		const quiet = turn(1, [clock()]);
		const impact = decisionImpact("a1", [quiet], START);
		assert.ok(impact);
		assert.equal(impact.happened, null);
		assert.deepEqual(impact.facts, []);
		assert.deepEqual(impact.people, []);
		assert.equal(isQuiet(impact), true);
	});

	test("a change that ends where it started is left out", () => {
		const back = turn(1, [
			event("staff_tired", "Housekeeper is more tired", [
				set("staff-housekeeper", "fatigue", 0, 5),
			]),
			event("staff_rested", "Housekeeper rested", [
				set("staff-housekeeper", "fatigue", 5, 0),
			]),
			clock(),
		]);
		const impact = decisionImpact("a1", [back], START);
		assert.ok(impact);
		assert.equal(impact.happened, "Housekeeper is more tired");
		assert.deepEqual(impact.people, []);
	});

	test("waits while the history doesn't hold the decision yet", () => {
		assert.equal(decisionImpact("a1", [], START), null);
	});

	test("waits while the world was fetched before the Turn committed", () => {
		assert.equal(decisionImpact("a1", [relocation], START), null);
	});

	test("an earlier decision is measured without the Turns after it", () => {
		const overtime = turn(2, [
			event("overtime_paid", "Paid 300 overtime", [
				set("hotel", "budget", 3800, 3500),
				set("staff-housekeeper", "fatigue", 0, 10),
			]),
			clock(),
		]);
		const world = apply(apply(START, relocation), overtime);
		const first = decisionImpact("a1", [relocation, overtime], world);
		assert.ok(first);
		assert.deepEqual(
			first.facts.find((f) => f.id === "budget"),
			{
				id: "budget",
				label: "Budget",
				before: 5000,
				after: 3800,
				from: "5,000",
				to: "3,800",
				change: "−1,200",
			},
		);
		const second = decisionImpact("a2", [relocation, overtime], world);
		assert.ok(second);
		assert.deepEqual(
			second.facts.map((f) => [f.id, f.before, f.after]),
			[["budget", 3800, 3500]],
		);
		assert.deepEqual(
			second.people.map((p) => [p.label, p.change]),
			[["Housekeeper fatigue", "+10"]],
		);
	});
});

describe("undoTurn", () => {
	test("puts the world back as it was, without touching the given world", () => {
		const world = apply(START, relocation);
		const snapshot = JSON.stringify(world);
		const before = undoTurn(world, relocation);
		assert.equal(JSON.stringify(world), snapshot);
		assert.deepEqual(
			before.relationships.map((r) => [r.type, r.source, r.target]),
			[["STAYS_IN", "guest-lee", "room-203"]],
		);
		const hotel = before.entities.find((e) => e.id === "hotel");
		assert.equal(hotel?.props.budget, 5000);
		const lee = before.entities.find((e) => e.id === "guest-lee");
		assert.equal(lee?.props.satisfaction, 70);
	});

	test("undoes a link by its ends when the world gave it a new id", () => {
		const world = apply(START, relocation);
		const renamed = {
			...world,
			relationships: world.relationships.map((r) => ({
				...r,
				id: `branch-${r.id}`,
			})),
		};
		const before = undoTurn(renamed, relocation);
		assert.deepEqual(
			before.relationships.map((r) => r.target),
			["room-203"],
		);
	});
});

describe("worldReflects", () => {
	test("is true only once the world shows the Turn's end state", () => {
		assert.equal(worldReflects(START, relocation), false);
		assert.equal(worldReflects(apply(START, relocation), relocation), true);
		assert.equal(worldReflects(START, undefined), true);
	});
});

describe("signed", () => {
	test("always writes the sign, with a real minus", () => {
		assert.equal(signed(-1200), "−1,200");
		assert.equal(signed(5), "+5");
		assert.equal(signed(0), "+0");
	});
});

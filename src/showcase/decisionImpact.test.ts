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
	type DecisionImpact,
	decisionImpact,
	type ImpactReading,
	isQuiet,
	signed,
	undoTurn,
	worldReflects,
} from "./decisionImpact.ts";

// The API's world view says which Turn it shows. Declared here too, so the fixtures type-check whether or not
// WorldView itself declares the field yet.
type TurnedWorld = WorldView & { turn: number };

/** The same world without its Turn number, as an API that doesn't send one would give it. */
const unnumbered = (world: TurnedWorld): WorldView =>
	({ ...world, turn: undefined }) as unknown as WorldView;

const historyOf = (...turns: TurnRecord[]) => ({ timeline_id: "t1", turns });

/** The impact, failing the test when it isn't ready. */
function ready(reading: ImpactReading): DecisionImpact {
	assert.equal(reading.ready, true, JSON.stringify(reading));
	if (!reading.ready) throw new Error("not ready");
	return reading.impact;
}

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

const START: TurnedWorld = {
	timeline_id: "t1",
	turn: 0,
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
function apply(world: TurnedWorld, t: TurnRecord): TurnedWorld {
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
	return { ...world, turn: t.number, entities, relationships };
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

// A second decision: overtime for the housekeeper.
const overtime = turn(2, [
	event("overtime_paid", "Paid 300 overtime", [
		set("hotel", "budget", 3800, 3500),
		set("staff-housekeeper", "fatigue", 0, 10),
	]),
	clock(),
]);

describe("decisionImpact", () => {
	test("says what happened and how the numbers moved", () => {
		const world = apply(START, relocation);
		const reading = decisionImpact("a1", historyOf(relocation), world);
		const impact = ready(reading);
		assert.equal(reading.ready && reading.verified, true);
		assert.equal(impact.turn, 1);
		assert.equal(impact.happened, "Lee family moved to Room 301");
		assert.deepEqual(
			impact.facts.map((f) => [f.label, f.from, f.to, f.change]),
			[
				["Budget", "5,000", "3,800", "\u22121,200"],
				["Rooms free to offer", "2", "1", "\u22121"],
				["Guests stranded", "1", "0", "\u22121"],
			],
		);
		// Satisfaction went 70 → 60 → 65 within the Turn: one line, first value to last.
		assert.deepEqual(
			impact.people.map((p) => [p.label, p.from, p.to, p.change]),
			[["Lee family satisfaction", "70", "65", "\u22125"]],
		);
		assert.equal(isQuiet(impact), false);
	});

	test("a decision that moved nothing but the clock is quiet", () => {
		const quiet = turn(1, [clock()]);
		const impact = ready(
			decisionImpact("a1", historyOf(quiet), apply(START, quiet)),
		);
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
		const impact = ready(
			decisionImpact("a1", historyOf(back), apply(START, back)),
		);
		assert.equal(impact.happened, "Housekeeper is more tired");
		assert.deepEqual(impact.people, []);
	});

	test("an earlier decision is measured without the Turns after it", () => {
		const world = apply(apply(START, relocation), overtime);
		const both = historyOf(relocation, overtime);
		const first = ready(decisionImpact("a1", both, world));
		assert.deepEqual(
			first.facts.find((f) => f.id === "budget"),
			{
				id: "budget",
				label: "Budget",
				before: 5000,
				after: 3800,
				from: "5,000",
				to: "3,800",
				change: "\u22121,200",
			},
		);
		const second = ready(decisionImpact("a2", both, world));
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

describe("decisionImpact waits until the history and world describe the same moment", () => {
	test("while the history doesn't hold the decision yet", () => {
		assert.deepEqual(decisionImpact("a1", historyOf(), START), {
			ready: false,
			behind: ["history"],
		});
	});

	test("while the world was fetched before the Turn committed", () => {
		assert.deepEqual(decisionImpact("a1", historyOf(relocation), START), {
			ready: false,
			behind: ["world"],
		});
	});

	test("while a newer world is paired with an older history", () => {
		// The world already shows the overtime Turn, which changed nothing the relocation set: judged by the
		// last Turn's changes alone the pair would pass, and the relocation would look like it cost 1,500.
		const newer = apply(apply(START, relocation), overtime);
		assert.deepEqual(decisionImpact("a1", historyOf(relocation), newer), {
			ready: false,
			behind: ["history"],
		});
		// Once the history catches up, the relocation is measured on its own.
		const caughtUp = ready(
			decisionImpact("a1", historyOf(relocation, overtime), newer),
		);
		assert.deepEqual(
			caughtUp.facts.find((f) => f.id === "budget")?.change,
			"\u22121,200",
		);
	});

	test("while an older world happens to match the later Turn's changes", () => {
		// This Turn tires the housekeeper and rests her again: its end state is what the older world already
		// shows, so only the Turn number tells the older world apart.
		const restless = turn(2, [
			event("staff_tired", "Housekeeper is more tired", [
				set("staff-housekeeper", "fatigue", 0, 5),
			]),
			event("staff_rested", "Housekeeper rested", [
				set("staff-housekeeper", "fatigue", 5, 0),
			]),
			clock(),
		]);
		const older = apply(START, relocation);
		assert.equal(worldReflects(older, restless), true);
		assert.deepEqual(
			decisionImpact("a2", historyOf(relocation, restless), older),
			{ ready: false, behind: ["world"] },
		);
		const current = apply(older, restless);
		assert.equal(
			ready(decisionImpact("a2", historyOf(relocation, restless), current))
				.turn,
			2,
		);
	});

	test("while the two come from different Timelines", () => {
		const world = { ...apply(START, relocation), timeline_id: "t2" };
		assert.deepEqual(decisionImpact("a1", historyOf(relocation), world), {
			ready: false,
			behind: ["history", "world"],
		});
	});

	test("without a Turn number from the world, it checks the last Turn's changes and isn't final", () => {
		assert.deepEqual(
			decisionImpact("a1", historyOf(relocation), unnumbered(START)),
			{ ready: false, behind: ["world"] },
		);
		const reading = decisionImpact(
			"a1",
			historyOf(relocation),
			unnumbered(apply(START, relocation)),
		);
		assert.equal(reading.ready, true);
		assert.equal(reading.ready && reading.verified, false);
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

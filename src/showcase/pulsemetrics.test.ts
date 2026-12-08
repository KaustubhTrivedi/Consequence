/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";
import type { WorldView } from "#/lib/api";
import {
	advanceLabel,
	clockAt,
	describeAction,
	keyFacts,
	nextBeat,
	pulseClock,
	pulseDetail,
	toGraph,
} from "./pulsemetrics.ts";
import { getShowcase } from "./registry.ts";
import { scenarioCards } from "./scenarios.ts";

function world(
	incident: Record<string, unknown>,
	extra: WorldView["entities"] = [],
): WorldView {
	return {
		timeline_id: "run-1-t1",
		turn: 1,
		entities: [
			{
				id: "inc_pulse_01",
				label: "Incident",
				props: {
					name: "Ingestion cluster lockout",
					now_min: 0,
					clock: "2:14 PM",
					progress_pct: 0,
					rollback_status: "ROLLING BACK",
					resolved: false,
					...incident,
				} as WorldView["entities"][number]["props"],
			},
			...extra,
		],
		relationships: [],
	};
}

test("clock times count from 2:14 PM", () => {
	assert.deepEqual([0, 18, 25, 30, 35, 46].map(clockAt), [
		"2:14 PM",
		"2:32 PM",
		"2:39 PM",
		"2:44 PM",
		"2:49 PM",
		"3:00 PM",
	]);
});

test("the light view's clock is the Incident's, not the engine's minutes", () => {
	assert.deepEqual(pulseClock(world({ clock: "2:29 PM", now_min: 15 })), {
		value: "2:29 PM",
		unit: "Tuesday afternoon",
	});
	assert.equal(pulseClock(undefined).value, "–");
	assert.equal(
		pulseDetail(world({ rollback_status: "SYNCING SHARD 4..." })),
		"Rollback SYNCING SHARD 4...",
	);
	assert.equal(pulseDetail(world({ resolved: true })), "Ingestion recovered");
});

test("the clock control names the next beat, then the jump to recovery", () => {
	assert.equal(nextBeat(world({ now_min: 6 })), 10);
	assert.equal(
		advanceLabel(world({ now_min: 6 })),
		"Let the clock run to 2:24 PM",
	);
	assert.equal(nextBeat(world({ now_min: 22 })), null);
	assert.equal(
		advanceLabel(world({ now_min: 22 })),
		"Let Elena go: jump to recovery",
	);
	assert.equal(advanceLabel(world({ resolved: true })), "Recovered");
});

test("key facts show the rollback bar, Sarah's slot and the live public post", () => {
	const facts = keyFacts(
		world({ progress_pct: 60 }, [
			{
				id: "sarah",
				label: "Person",
				props: { demo_status: "PENDING", demo_slot_min: 30 },
			},
			{
				id: "artifact-2",
				label: "Artifact",
				props: { active: true, clock: "2:39 PM" },
			},
			{
				id: "artifact-1",
				label: "Artifact",
				props: { active: false, clock: "2:32 PM" },
			},
		]),
	);
	assert.deepEqual(facts, [
		["Rollback", "60%"],
		["Sarah's demo", "Live at 2:44 PM"],
		["Public post", "ETA 2:39 PM"],
	]);
	assert.deepEqual(
		keyFacts(undefined).map(([, value]) => value),
		["–", "–", "–"],
	);
});

test("the graph bands the cast, the incident, promises and fallout, and marks bluffs and scars", () => {
	const graph = toGraph(
		world({}, [
			{ id: "sarah", label: "Person", props: { name: "Sarah Chen" } },
			{ id: "northstar", label: "Party", props: { name: "Northstar" } },
			{
				id: "promise-6-security",
				label: "Promise",
				props: { name: "Security guarantee", is_bluff: true },
			},
			{ id: "artifact-2", label: "Artifact", props: { active: false } },
			{ id: "scar-x", label: "Scar", props: { name: "A scar" } },
			{ id: "signal-x", label: "Signal", props: { name: "HN thread" } },
		]),
	);
	const byId = new Map(graph.nodes.map((n) => [n.id, n]));
	assert.equal(byId.get("inc_pulse_01")?.band, "Incident");
	assert.equal(byId.get("sarah")?.band, "Person");
	assert.equal(byId.get("northstar")?.band, "Party");
	assert.equal(byId.get("artifact-2")?.band, "Promise");
	assert.equal(byId.get("scar-x")?.band, "Signal");
	assert.equal(byId.get("promise-6-security")?.fill, "#f59e0b");
	assert.equal(byId.get("scar-x")?.fill, "#dc2626");
	assert.equal(byId.get("artifact-2")?.fill, "#94a3b8");
});

test("recorded decisions read in the IC's words", () => {
	assert.equal(
		describeAction({ type: "tell_sarah", params: { eta_clock: "2:39" } }),
		"told Sarah 2:39",
	);
	assert.equal(
		describeAction({
			type: "answer_devon",
			params: { decision: "approve_draft" },
		}),
		"posted Devon's draft",
	);
	assert.equal(
		describeAction({ type: "page_priya", params: {} }),
		"pulled Priya off the terminal",
	);
});

test("PulseMetrics has its own showcase with a clock control", () => {
	const showcase = getShowcase("pulsemetrics");
	assert.equal(showcase.advance?.type, "advance_clock");
	assert.equal(showcase.play?.title, "PulseMetrics: Tuesday, 2:14 PM");
	assert.equal(getShowcase("hotel-crisis").advance, undefined);
});

test("the home page lists PulseMetrics first as the flagship and Hotel as the quick demo", () => {
	const cards = scenarioCards({
		status: "success",
		data: [
			{
				name: "hotel-crisis",
				title: "Hotel Crisis",
				description: "Quick demo.",
				estimated_minutes: 1,
				flagship: false,
			},
			{
				name: "pulsemetrics",
				title: "PulseMetrics: Tuesday, 2:14 PM",
				description: "Incident command.",
				estimated_minutes: 4.5,
				flagship: true,
			},
		],
	});
	assert.deepEqual(
		cards.map(({ scenario, available }) => [scenario.name, available]),
		[
			["pulsemetrics", true],
			["hotel-crisis", true],
		],
	);
});

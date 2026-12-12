import assert from "node:assert/strict";
import test from "node:test";
import { type ScenarioSummary, startRun } from "#/lib/api";
import { getShowcase } from "#/showcase/registry";
import {
	DEFAULT_SCENARIO,
	parseScenarioSearch,
	scenarioCards,
	selectScenario,
} from "#/showcase/scenarios";

const flagship: ScenarioSummary = {
	name: "incident-response",
	title: "Incident Response",
	description: "Lead the incident response.",
	estimated_minutes: 4.5,
	flagship: true,
};

function builtInHotel(): ScenarioSummary {
	const hotel = selectScenario(undefined);
	assert.ok(hotel);
	return hotel;
}

test("the pending catalog has no cards before the server replies", () => {
	assert.deepEqual(scenarioCards({ status: "pending" }), []);
});

test("a failed catalog gives Hotel a startable card without claiming the flagship is absent", () => {
	const cards = scenarioCards({ status: "error" });
	assert.deepEqual(
		cards.map(({ scenario, available }) => [scenario.title, available]),
		[["Hotel Crisis", true]],
	);
	assert.equal(cards[0].scenario.estimated_minutes, 1);
});

test("a successful catalog without a flagship shows a locked flagship slot", () => {
	const cards = scenarioCards({
		status: "success",
		data: [builtInHotel()],
	});
	assert.deepEqual(
		cards.map(({ scenario, available }) => [scenario.title, available]),
		[
			["PulseMetrics: Tuesday, 2:14 PM", false],
			["Hotel Crisis", true],
		],
	);
	assert.equal(cards[1].scenario.estimated_minutes, 1);
});

test("any registered flagship replaces the placeholder and is listed first", () => {
	const hotel = builtInHotel();
	assert.deepEqual(
		scenarioCards({ status: "success", data: [hotel, flagship] }),
		[
			{ scenario: flagship, available: true },
			{ scenario: hotel, available: true },
		],
	);
});

test("a failed refresh preserves a known flagship while retry is available", () => {
	assert.deepEqual(scenarioCards({ status: "error", data: [flagship] }), [
		{ scenario: flagship, available: true },
	]);
});

test("legacy play and judge selections default to Hotel and keep the timeline", () => {
	const search = parseScenarioSearch({
		timeline: "run-5-t1",
		scenario: ["bad"],
	});
	assert.equal(search.timeline, "run-5-t1");
	assert.equal(
		selectScenario(undefined, search.scenario)?.name,
		DEFAULT_SCENARIO,
	);
});

test("an explicit selection must be registered and a saved timeline takes precedence", () => {
	const hotel = builtInHotel();
	const catalog = [hotel, flagship];
	assert.equal(selectScenario(catalog, flagship.name), flagship);
	assert.equal(selectScenario(catalog, hotel.name, flagship.name), flagship);
	assert.equal(selectScenario(catalog, "production-outage"), undefined);
	assert.equal(selectScenario(undefined, flagship.name), undefined);
	assert.equal(selectScenario([], hotel.name), undefined);
});

test("run creation sends the chosen scenario to the API", async (t) => {
	const run = { run_id: "run-2", timeline_id: "run-2-t1" };
	const fetch = t.mock.method(globalThis, "fetch", async () =>
		Response.json(run),
	);

	assert.deepEqual(await startRun(flagship.name, 9), run);
	assert.deepEqual(fetch.mock.calls[0].arguments[1], {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ scenario: flagship.name, seed: 9 }),
	});
});

test("unnamed showcases render generic world nodes without Hotel facts or practice lines", () => {
	const generic = getShowcase(flagship.name);
	const world = {
		timeline_id: "run-2-t1",
		turn: 0,
		entities: [{ id: "service", label: "Service", props: { name: "API" } }],
		relationships: [],
	};
	const graph = generic.graph(world);
	assert.equal(graph.nodes[0].label, "API");
	assert.deepEqual(generic.graphBands(graph.nodes), [
		{ band: "Service", row: 0 },
	]);
	assert.equal(generic.facts, undefined);
	assert.equal(generic.practiceLines, undefined);
	assert.ok(getShowcase(DEFAULT_SCENARIO).facts);
	assert.ok(getShowcase(DEFAULT_SCENARIO).practiceLines?.length);
});

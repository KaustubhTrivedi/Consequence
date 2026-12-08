import type { ScenarioSummary } from "#/lib/api";

export const DEFAULT_SCENARIO = "hotel-crisis";

const hotel: ScenarioSummary = {
	name: DEFAULT_SCENARIO,
	title: "Hotel Crisis",
	description:
		"Manage a flooded hotel floor an hour before a VIP wedding party checks in.",
	estimated_minutes: 1,
	flagship: false,
};

const upcoming: ScenarioSummary = {
	name: "production-outage",
	title: "Production Outage",
	description: "Lead the incident response during a SaaS outage.",
	estimated_minutes: 4.5,
	flagship: true,
};

export function selectScenario(
	scenarios: ScenarioSummary[] | undefined,
	requested = DEFAULT_SCENARIO,
	persisted?: string,
) {
	return (scenarios ?? [hotel]).find(
		(scenario) => scenario.name === (persisted ?? requested),
	);
}

export function scenarioCards(scenarios: ScenarioSummary[] | undefined) {
	const catalog = scenarios ?? [hotel];
	const cards = [...catalog]
		.sort((a, b) => Number(b.flagship) - Number(a.flagship))
		.map((scenario) => ({ scenario, available: true }));
	if (!catalog.some((scenario) => scenario.flagship)) {
		cards.unshift({ scenario: upcoming, available: false });
	}
	return cards;
}

export interface ScenarioSearch {
	scenario?: string;
	timeline?: string;
}

export function parseScenarioSearch(
	search: Record<string, unknown>,
): ScenarioSearch {
	return {
		scenario: typeof search.scenario === "string" ? search.scenario : undefined,
		timeline: typeof search.timeline === "string" ? search.timeline : undefined,
	};
}

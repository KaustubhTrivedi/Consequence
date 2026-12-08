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

/** The flagship's card while a server that doesn't register it yet answers the catalog: shown, not startable. */
const upcoming: ScenarioSummary = {
	name: "pulsemetrics",
	title: "PulseMetrics: Tuesday, 2:14 PM",
	description:
		"Incident command during a SaaS outage: hold the perimeter around the engineer fixing it while Sales, PR, your largest customer and the CEO close in.",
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

export interface ScenarioCatalogState {
	status: "pending" | "error" | "success";
	data?: ScenarioSummary[];
}

export interface ScenarioCard {
	scenario: ScenarioSummary;
	available: boolean;
}

/**
 * Cards for the home page. Nothing is shown until the server replies, so a
 * registered flagship never flashes as a placeholder. After a failure only the
 * built-in Hotel card (or the last known catalog) is shown, without claiming the
 * flagship is absent. The "coming soon" slot appears only when a successful
 * reply lists no flagship.
 */
export function scenarioCards({
	status,
	data,
}: ScenarioCatalogState): ScenarioCard[] {
	if (status === "pending") return [];
	const catalog = data ?? [hotel];
	const cards = [...catalog]
		.sort((a, b) => Number(b.flagship) - Number(a.flagship))
		.map((scenario) => ({ scenario, available: true }));
	if (status === "success" && !catalog.some((scenario) => scenario.flagship)) {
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

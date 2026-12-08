import { createFileRoute, redirect } from "@tanstack/react-router";
import { ScenarioHome } from "#/components/ScenarioHome";
import { parseScenarioSearch } from "#/showcase/scenarios";

export const Route = createFileRoute("/")({
	validateSearch: parseScenarioSearch,
	beforeLoad: ({ search }) => {
		if (search.timeline || search.scenario) {
			throw redirect({ to: "/play", search, replace: true });
		}
	},
	component: ScenarioHome,
});

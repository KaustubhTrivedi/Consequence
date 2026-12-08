import { useMutation, useQuery } from "@tanstack/react-query";
import { fetchScenarios, fetchTimeline, startRun } from "#/lib/api";
import { getShowcase } from "#/showcase/registry";
import {
	DEFAULT_SCENARIO,
	type ScenarioSearch,
	selectScenario,
} from "#/showcase/scenarios";

export const playKey = (timeline: string) => ["play", timeline];

export function useScenarioCatalog() {
	return useQuery({
		queryKey: ["scenarios"],
		queryFn: ({ signal }) => fetchScenarios(signal),
		retry: false,
		networkMode: "always",
		staleTime: 30_000,
	});
}

export function useScenarioSession(
	{ scenario, timeline }: ScenarioSearch,
	onStarted: (search: ScenarioSearch) => void,
) {
	const status = useQuery({
		queryKey: [...playKey(timeline ?? ""), "status"],
		queryFn: () => fetchTimeline(timeline ?? ""),
		enabled: Boolean(timeline),
	});
	const catalog = useScenarioCatalog();
	const name = status.data?.scenario_name ?? scenario ?? DEFAULT_SCENARIO;
	const selection = selectScenario(
		catalog.data,
		scenario,
		status.data?.scenario_name,
	);
	const title = status.data?.scenario || selection?.title || name;
	const start = useMutation({
		mutationFn: (selected: string) => startRun(selected),
		onSuccess: (run, selected) =>
			onStarted({ scenario: selected, timeline: run.timeline_id }),
	});
	return {
		title,
		name,
		selection,
		waitingForCatalog: catalog.isLoading,
		// A bare Timeline URL may belong to any Scenario. Wait for its identity
		// before applying domain-specific graph bands, which may omit other entity types.
		showcase: getShowcase(timeline && !status.data ? "" : name),
		start,
	};
}

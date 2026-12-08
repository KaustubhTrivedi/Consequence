import { createFileRoute } from "@tanstack/react-router";
import { JudgeScreen } from "#/components/judge/JudgeScreen";
import { parseScenarioSearch } from "#/showcase/scenarios";

export const Route = createFileRoute("/judge")({
	validateSearch: parseScenarioSearch,
	component: Judge,
});

function Judge() {
	const search = Route.useSearch();
	const navigate = Route.useNavigate();
	return (
		<JudgeScreen
			{...search}
			onStarted={(search) => void navigate({ search })}
		/>
	);
}

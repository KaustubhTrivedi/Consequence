import { createFileRoute } from "@tanstack/react-router";
import { DevView } from "#/components/dev/DevView";
import { parseScenarioSearch } from "#/showcase/scenarios";

export const Route = createFileRoute("/dev")({
	validateSearch: parseScenarioSearch,
	component: Dev,
});

function Dev() {
	const search = Route.useSearch();
	const navigate = Route.useNavigate();
	return (
		<DevView {...search} onStarted={(search) => void navigate({ search })} />
	);
}

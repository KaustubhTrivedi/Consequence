import { createFileRoute } from "@tanstack/react-router";
import { PlayScreen } from "#/components/play/PlayScreen";
import { parseScenarioSearch } from "#/showcase/scenarios";

export const Route = createFileRoute("/play")({
	validateSearch: parseScenarioSearch,
	component: Play,
});

function Play() {
	const search = Route.useSearch();
	const navigate = Route.useNavigate();
	return (
		<PlayScreen {...search} onStarted={(search) => void navigate({ search })} />
	);
}

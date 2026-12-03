import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { DevView } from "#/components/dev/DevView";

export const Route = createFileRoute("/dev")({
	validateSearch: z.object({ timeline: z.string().optional() }),
	component: Dev,
});

function Dev() {
	const { timeline } = Route.useSearch();
	return <DevView timeline={timeline} />;
}

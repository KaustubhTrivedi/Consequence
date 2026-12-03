import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { PlayScreen } from "#/components/play/PlayScreen";

export const Route = createFileRoute("/")({
	validateSearch: z.object({ timeline: z.string().optional() }),
	component: Play,
});

function Play() {
	const { timeline } = Route.useSearch();
	return <PlayScreen timeline={timeline} />;
}

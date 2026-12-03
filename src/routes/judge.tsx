import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { JudgeScreen } from "#/components/judge/JudgeScreen";

export const Route = createFileRoute("/judge")({
	validateSearch: z.object({ timeline: z.string().optional() }),
	component: Judge,
});

function Judge() {
	const { timeline } = Route.useSearch();
	return <JudgeScreen timeline={timeline} />;
}

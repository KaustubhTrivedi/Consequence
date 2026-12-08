import { Link } from "@tanstack/react-router";
import { useScenarioSession } from "#/components/scenarioSession";
import type { ScenarioSearch } from "#/showcase/scenarios";
import { PlayView } from "./PlayView";
import { ScenarioStart } from "./ScenarioStart";

export function PlayScreen({
	scenario,
	timeline,
	onStarted,
}: ScenarioSearch & { onStarted: (search: ScenarioSearch) => void }) {
	const session = useScenarioSession({ scenario, timeline }, onStarted);
	if (!timeline) return <ScenarioStart mode="play" session={session} />;

	return (
		<main className="mx-auto max-w-5xl">
			<header className="flex flex-wrap items-center justify-between gap-2 px-4 pt-4 sm:px-6">
				<h1 className="text-xl font-semibold">{session.title}</h1>
				<Link to="/" className="text-sm font-semibold underline">
					All scenarios
				</Link>
			</header>
			<PlayView
				timelineId={timeline}
				showcase={session.showcase}
				onPlayAgain={() => session.start.mutate(session.name)}
				playingAgain={session.start.isPending}
			/>
			{session.start.isError && (
				<p role="alert" className="px-6 pb-6 text-red-700">
					Couldn't start again. {session.start.error.message}
				</p>
			)}
		</main>
	);
}

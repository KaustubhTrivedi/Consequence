// Judge mode at `/judge`: the play screen on the left, the live graph of the same Timeline on the right.
// Split 50/50 on wide screens, stacked on narrow ones. The Timeline is in the URL, like the play screen.

import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { readSavedSentences } from "#/components/play/decisionSentences";
import { PlayView } from "#/components/play/PlayView";
import { ScenarioStart } from "#/components/play/ScenarioStart";
import { useScenarioSession } from "#/components/scenarioSession";
import type { Showcase } from "#/showcase/registry";
import type { ScenarioSearch } from "#/showcase/scenarios";
import { JudgeGraph } from "./JudgeGraph";
import type { LiveCall, PendingOffer } from "./position";

export function JudgeScreen({
	scenario,
	timeline,
	onStarted,
}: ScenarioSearch & { onStarted: (search: ScenarioSearch) => void }) {
	const session = useScenarioSession({ scenario, timeline }, onStarted);
	if (!timeline) return <ScenarioStart mode="judge" session={session} />;

	return (
		<Split
			key={timeline}
			timeline={timeline}
			scenario={session.name}
			title={session.title}
			showcase={session.showcase}
			onPlayAgain={() => session.start.mutate(session.name)}
			playingAgain={session.start.isPending}
			error={session.start.isError ? session.start.error.message : null}
		/>
	);
}

function Split({
	timeline,
	scenario,
	title,
	showcase,
	onPlayAgain,
	playingAgain,
	error,
}: {
	timeline: string;
	scenario: string;
	title: string;
	showcase: Showcase;
	onPlayAgain: () => void;
	playingAgain: boolean;
	error: string | null;
}) {
	// The decisions' own sentences, so the caption on the right reads as the trainee heard it. Saved ones
	// come back after a reload, like on the left; new ones arrive as decisions commit.
	const [sentences, setSentences] = useState<Record<string, string>>(() =>
		readSavedSentences(timeline),
	);
	// The Proposal the current call has open, lit on the graph with the call until it's agreed or dropped.
	const [offer, setOffer] = useState<PendingOffer | null>(null);
	// The call going on now, as the play pane shows it, so both panes agree the moment it ends.
	const [call, setCall] = useState<LiveCall | null>(null);
	return (
		<div className="flex flex-col lg:h-screen">
			<header className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b bg-gray-900 px-4 py-2 text-sm text-white">
				<span className="font-semibold">Judge mode</span>
				<span className="text-gray-300">
					{showcase.judge.location || title}
				</span>
				<span className="ml-auto flex flex-wrap gap-x-4 gap-y-1 text-gray-300">
					<Link
						to="/play"
						search={{ scenario, timeline }}
						className="underline hover:text-white"
					>
						Player view
					</Link>
					<Link
						to="/dev"
						search={{ scenario, timeline }}
						className="underline hover:text-white"
					>
						Developer view
					</Link>
					<Link to="/" className="underline hover:text-white">
						All scenarios
					</Link>
				</span>
			</header>
			<div className="grid min-h-0 flex-1 lg:grid-cols-2">
				<section
					aria-label={showcase.judge.scenarioPane}
					className="min-w-0 border-b lg:overflow-y-auto lg:border-r lg:border-b-0"
				>
					<PlayView
						timelineId={timeline}
						showcase={showcase}
						onPlayAgain={onPlayAgain}
						playingAgain={playingAgain}
						onDecision={(id, sentence) =>
							setSentences((prev) => ({ ...prev, [id]: sentence }))
						}
						onOffer={setOffer}
						onCall={setCall}
					/>
					{error && (
						<p className="px-6 pb-6 text-red-700">
							Couldn't start again. {error}
						</p>
					)}
				</section>
				<section
					aria-label={showcase.judge.graphPane}
					className="min-h-0 min-w-0"
				>
					<JudgeGraph
						key={timeline}
						timelineId={timeline}
						showcase={showcase}
						sentences={sentences}
						offer={offer}
						onLine={call}
					/>
				</section>
			</div>
		</div>
	);
}

// Judge mode at `/judge`: the play screen on the left, the live graph of the same Timeline on the right.
// Split 50/50 on wide screens, stacked on narrow ones. The Timeline is in the URL, like the play screen.

import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { readSavedSentences } from "#/components/play/decisionSentences";
import { PlayView } from "#/components/play/PlayView";
import { Preflight } from "#/components/play/Preflight";
import { startRun } from "#/lib/api";
import { JUDGE_COPY } from "#/showcase/hotel";
import { JudgeGraph } from "./JudgeGraph";
import type { LiveCall, PendingOffer } from "./position";

export function JudgeScreen({ timeline }: { timeline?: string }) {
	const navigate = useNavigate({ from: "/judge" });
	const start = useMutation({
		mutationFn: () => startRun(),
		onSuccess: (run) => navigate({ search: { timeline: run.timeline_id } }),
	});

	if (!timeline)
		return (
			<main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-5 p-8">
				<h1 className="text-3xl font-semibold">{JUDGE_COPY.title}</h1>
				<p className="text-gray-700">{JUDGE_COPY.intro}</p>
				<Preflight>
					<button
						type="button"
						onClick={() => start.mutate()}
						disabled={start.isPending}
						className="self-start rounded bg-gray-900 px-5 py-2.5 text-white hover:bg-gray-700 disabled:opacity-50"
					>
						{start.isPending ? "Starting…" : JUDGE_COPY.start}
					</button>
				</Preflight>
				{start.isError && (
					<p className="text-red-700">Couldn't start: {start.error.message}</p>
				)}
			</main>
		);

	return (
		<Split
			// Keyed so a new shift starts with a clean screen.
			key={timeline}
			timeline={timeline}
			onPlayAgain={() => start.mutate()}
			playingAgain={start.isPending}
			error={start.isError ? start.error.message : null}
		/>
	);
}

function Split({
	timeline,
	onPlayAgain,
	playingAgain,
	error,
}: {
	timeline: string;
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
				<span className="text-gray-300">{JUDGE_COPY.hotelName}</span>
				<span className="ml-auto flex gap-4 text-gray-300">
					<Link
						to="/"
						search={{ timeline }}
						className="underline hover:text-white"
					>
						Player view
					</Link>
					<Link
						to="/dev"
						search={{ timeline }}
						className="underline hover:text-white"
					>
						Developer view
					</Link>
				</span>
			</header>
			<div className="grid min-h-0 flex-1 lg:grid-cols-2">
				<section
					aria-label={JUDGE_COPY.scenarioPane}
					className="min-w-0 border-b lg:overflow-y-auto lg:border-r lg:border-b-0"
				>
					<PlayView
						timelineId={timeline}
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
							Couldn't start a new shift: {error}
						</p>
					)}
				</section>
				<section aria-label={JUDGE_COPY.graphPane} className="min-h-0 min-w-0">
					<JudgeGraph
						key={timeline}
						timelineId={timeline}
						sentences={sentences}
						offer={offer}
						onLine={call}
					/>
				</section>
			</div>
		</div>
	);
}

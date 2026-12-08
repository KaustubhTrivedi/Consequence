// The play screen for one Timeline: voice plus a light view. Judge mode shows this same view beside the graph.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import {
	type LiveCall,
	liveCall,
	type PendingOffer,
} from "#/components/judge/position";
import {
	fetchCalls,
	fetchHistory,
	fetchScore,
	fetchTimeline,
	fetchWorld,
	openConversation,
} from "#/lib/api";
import {
	actorName,
	describeAction,
	keyFacts,
	roomStates,
} from "#/showcase/hotel";
import { CallStage } from "./CallStage";
import { DecisionImpact } from "./DecisionImpact";
import { decisionsStoreKey } from "./decisionSentences";
import {
	Clock,
	Decisions,
	Facts,
	Reachable,
	Rooms,
	Waiting,
} from "./LightView";
import { ShiftSummary } from "./ShiftSummary";
import { useCallCards } from "./useCallCards";

/** Every query of one Timeline's play screen shares this prefix, so one invalidation re-reads them all. */
const playKey = (timelineId: string) => ["play", timelineId];

/** The play screen for one Timeline. Keyed by it, so a new shift (or a switch of Timeline) starts from a clean screen. */
export function PlayView(props: PlayViewProps) {
	return <TimelinePlay key={props.timelineId} {...props} />;
}

interface PlayViewProps {
	timelineId: string;
	/** Shown at the end of the shift. */
	onPlayAgain?: () => void;
	playingAgain?: boolean;
	/** Told of each decision's own sentence as it commits (judge mode captions the graph with it). */
	onDecision?: (actionId: string, sentence: string) => void;
	/** Told of the Proposal each exchange leaves open in a call, or null (judge mode lights it on the graph). */
	onOffer?: (offer: PendingOffer | null) => void;
	/** Told of the call going on now as this screen shows it, or null (judge mode lights it on the graph). */
	onCall?: (call: LiveCall | null) => void;
}

function TimelinePlay({
	timelineId,
	onPlayAgain,
	playingAgain,
	onDecision,
	onOffer,
	onCall,
}: PlayViewProps) {
	const queryClient = useQueryClient();
	const status = useQuery({
		queryKey: [...playKey(timelineId), "status"],
		queryFn: () => fetchTimeline(timelineId),
	});
	const world = useQuery({
		queryKey: [...playKey(timelineId), "world"],
		queryFn: () => fetchWorld(timelineId),
	});
	const calls = useQuery({
		queryKey: [...playKey(timelineId), "calls"],
		queryFn: () => fetchCalls(timelineId),
	});
	const history = useQuery({
		queryKey: [...playKey(timelineId), "history"],
		queryFn: () => fetchHistory(timelineId),
	});
	const ended = status.data?.status === "ended";
	const score = useQuery({
		queryKey: [...playKey(timelineId), "score"],
		queryFn: () => fetchScore(timelineId),
		enabled: ended,
	});

	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: playKey(timelineId) });

	// The decisions' own sentences, by Action id. A Turn this tab didn't hear committed (after a reload)
	// reads from the history instead.
	const [sentences, setSentences] = useState<Record<string, string>>({});
	// Kept for the tab's session, so a reload doesn't swap them for the dry fallback below.
	const storeKey = decisionsStoreKey(timelineId);
	useEffect(() => {
		try {
			const saved = sessionStorage.getItem(storeKey);
			if (saved) setSentences((now) => ({ ...JSON.parse(saved), ...now }));
		} catch {
			// Storage blocked or unreadable: the fallback wording is used.
		}
	}, [storeKey]);
	useEffect(() => {
		if (Object.keys(sentences).length === 0) return;
		try {
			sessionStorage.setItem(storeKey, JSON.stringify(sentences));
		} catch {
			// Storage blocked or full: nothing to do.
		}
	}, [storeKey, sentences]);
	const decisions = useMemo(
		() =>
			(history.data?.turns ?? []).map(
				(turn) =>
					sentences[turn.action.id] ??
					(world.data
						? `${actorName(turn.action.actor, world.data)}: ${describeAction(turn.action, world.data)}`
						: turn.action.type.replaceAll("_", " ")),
			),
		[history.data, sentences, world.data],
	);

	// The decision that committed last in this tab: "What changed" shows its impact until the next one.
	const [lastDecision, setLastDecision] = useState<string | null>(null);
	// Where focus goes when the trainee dismisses it.
	const playColumn = useRef<HTMLDivElement>(null);

	const { cards, close, dismiss } = useCallCards(
		calls.isSuccess ? calls.data.current : undefined,
	);
	// The call going on now as this screen shows it: a call it closed is over before the server's next word.
	const live = liveCall(
		calls.isSuccess ? calls.data.current : undefined,
		cards,
		ended,
	);
	const liveKey = live ? `${live.id}|${live.character}|${live.status}` : "";
	// biome-ignore lint/correctness/useExhaustiveDependencies: report only when the call itself changes, not each transcript line.
	useEffect(() => {
		onCall?.(live);
	}, [liveKey]);
	// The call the trainee just answered or placed: focus moves into it.
	const [focusId, setFocusId] = useState<string | null>(null);
	const names = useMemo(
		() => new Map((calls.data?.reachable ?? []).map((c) => [c.uid, c.name])),
		[calls.data],
	);

	const call = useMutation({
		mutationFn: (character: string) => openConversation(timelineId, character),
		onSuccess: (opened) => setFocusId(opened.id),
		// A 409 means someone rang first: the refresh shows it.
		onSettled: () => refresh(),
	});

	if (status.isError && !status.data)
		return (
			<div className="p-6">
				<p className="text-red-700">This shift couldn't be loaded.</p>
				{onPlayAgain && (
					<button
						type="button"
						onClick={onPlayAgain}
						className="mt-3 rounded bg-gray-900 px-4 py-2 text-white hover:bg-gray-700"
					>
						Start a new shift
					</button>
				)}
			</div>
		);

	return (
		<div className="@container flex min-w-0 flex-col gap-5 p-4 sm:p-6">
			<header className="flex flex-col gap-3">
				{status.data ? (
					<Clock status={status.data} />
				) : (
					<p className="text-gray-500">Loading…</p>
				)}
				<Facts facts={world.data ? keyFacts(world.data) : undefined} />
			</header>
			<div className="grid gap-5 @3xl:grid-cols-[minmax(0,1fr)_18rem]">
				<div
					ref={playColumn}
					tabIndex={-1}
					className="flex min-w-0 flex-col gap-4 rounded focus-visible:outline-2 focus-visible:outline-gray-900"
				>
					{status.data && ended && (
						<ShiftSummary
							status={status.data}
							score={score.data}
							scoreFailed={score.isError}
							onPlayAgain={onPlayAgain}
							playingAgain={playingAgain}
						/>
					)}
					<CallStage
						timelineId={timelineId}
						ringing={calls.data?.current}
						cards={cards}
						nameOf={(uid) => names.get(uid) ?? uid}
						onChanged={refresh}
						onDecision={(actionId, sentence) => {
							setSentences((prev) => ({ ...prev, [actionId]: sentence }));
							setLastDecision(actionId);
							onDecision?.(actionId, sentence);
						}}
						onOffer={onOffer}
						onClosed={close}
						onDismiss={dismiss}
						onFocusCall={setFocusId}
						focusId={focusId}
						ended={ended}
					/>
					{calls.isError && !calls.data && (
						<p className="text-red-700">Couldn't reach the hotel line.</p>
					)}
				</div>
				<aside className="flex min-w-0 flex-col gap-5">
					<DecisionImpact
						actionId={lastDecision}
						history={history.data}
						world={world.data}
						unavailable={history.isError || world.isError}
						// Joins a fetch already on its way rather than restarting it.
						onBehind={(behind) => {
							if (behind.includes("history"))
								void history.refetch({ cancelRefetch: false });
							if (behind.includes("world"))
								void world.refetch({ cancelRefetch: false });
						}}
						focusAfterDismiss={playColumn}
					/>
					<Waiting waiting={calls.data?.waiting ?? []} />
					<Reachable
						reachable={calls.data?.reachable ?? []}
						calling={call.isPending ? (call.variables ?? null) : null}
						onCall={(uid) => call.mutate(uid)}
					/>
					<Rooms rooms={world.data ? roomStates(world.data) : undefined} />
					<Decisions sentences={decisions} />
				</aside>
			</div>
		</div>
	);
}

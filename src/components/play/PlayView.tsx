// The play screen for one Timeline: voice plus a light view. Judge mode shows this same view beside the graph.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useReplyQueue } from "#/components/ConversationVoice";
import {
	type LiveCall,
	liveCall,
	type PendingOffer,
} from "#/components/judge/position";
import { playKey } from "#/components/scenarioSession";
import {
	ApiError,
	answerConversation,
	closeConversation,
	declineConversation,
	fetchCalls,
	fetchHistory,
	fetchScore,
	fetchTimeline,
	fetchWorld,
	openConversation,
	resumeConversation,
	submitAction,
} from "#/lib/api";
import {
	type QueueEntry,
	queueEntries,
	type SwitchOutcome,
} from "#/lib/callQueue";
import { actorName } from "#/showcase/hotel";
import type { Showcase } from "#/showcase/registry";
import {
	CallAnnouncer,
	CallQueueIndicator,
	QueueList,
	useCallAlerts,
} from "./CallQueue";
import { CallStage } from "./CallStage";
import { DecisionImpact } from "./DecisionImpact";
import { decisionsStoreKey } from "./decisionSentences";
import {
	AdvanceClock,
	Clock,
	Decisions,
	Facts,
	Reachable,
	Rooms,
} from "./LightView";
import { ShiftSummary } from "./ShiftSummary";
import { useCallCards } from "./useCallCards";

/** The play screen for one Timeline. Keyed by it, so a new shift (or a switch of Timeline) starts from a clean screen. */
export function PlayView(props: PlayViewProps) {
	return <TimelinePlay key={props.timelineId} {...props} />;
}

interface PlayViewProps {
	timelineId: string;
	showcase: Showcase;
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
	showcase,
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
	// When the call queue was last read into the cache (data or error), rendered or not.
	const callsReadAt = () => {
		const state = queryClient.getQueryState([...playKey(timelineId), "calls"]);
		return state ? Math.max(state.dataUpdatedAt, state.errorUpdatedAt) : 0;
	};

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
						? `${actorName(turn.action.actor, world.data)}: ${showcase.describeAction(turn.action, world.data)}`
						: turn.action.type.replaceAll("_", " ")),
			),
		[history.data, sentences, world.data, showcase],
	);

	// The decision that committed last in this tab: "What changed" shows its impact until the next one.
	const [lastDecision, setLastDecision] = useState<string | null>(null);
	// Where focus goes when the trainee dismisses it.
	const playColumn = useRef<HTMLDivElement>(null);

	const entries = useMemo(
		() => queueEntries(calls.data, ended),
		[calls.data, ended],
	);
	const heldIds = useMemo(
		() =>
			entries.filter((e) => e.status === "held").map((e) => e.conversation_id),
		[entries],
	);
	const { cards, close, dismiss } = useCallCards(
		calls.isSuccess ? calls.data.current : undefined,
		heldIds,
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
	const nameOf = (uid: string) => names.get(uid) ?? uid;
	// The screen's one reply queue, shared by every call card: a switch interrupts it.
	const replyQueue = useReplyQueue(timelineId);
	const alerts = useCallAlerts(calls.data?.current, entries, nameOf);
	const openCall = cards.find((card) => card.status === "open") ?? null;
	// The call being switched away from, until the switch settles: its card takes no input and nothing of it plays.
	const [leavingId, setLeavingId] = useState<string | null>(null);
	// Whichever call is open is the active one: its replies may play (again, once it is resumed).
	const openId = openCall?.id;
	useEffect(() => {
		if (openId && openId !== leavingId) replyQueue.activate(openId);
	}, [openId, leavingId, replyQueue]);

	// Lets time pass, for a Scenario whose clock moves only when the Participant lets it run to the next beat.
	const advance = useMutation({
		mutationFn: (type: string) =>
			submitAction(timelineId, { type, params: {} }),
		onSettled: () => refresh(),
	});

	const call = useMutation({
		mutationFn: (character: string) => openConversation(timelineId, character),
		onSuccess: (opened) => setFocusId(opened.id),
		// A 409 means someone rang first: the refresh shows it.
		onSettled: () => refresh(),
	});

	// Jump to a caller in the queue: answer a ringing call or resume a held one. The server puts the open call on
	// hold in the same write. Its voice stops first, so a reply still loading or playing for it never plays over the
	// next call (its card leaves for the queue, closing its microphone).
	const queueAction = useMutation({
		mutationFn: ({
			entry,
			action,
		}: {
			entry: QueueEntry;
			action: "switch" | "decline" | "hang up";
		}) => {
			const id = entry.conversation_id;
			if (action === "decline") return declineConversation(id);
			if (action === "hang up") return closeConversation(id);
			return entry.status === "held"
				? resumeConversation(id)
				: answerConversation(id);
		},
		onMutate: ({ action }) => {
			if (action !== "switch") return null;
			// The outgoing call goes quiet and still at once: its voice stops, and its replies, replays and microphone
			// are refused until it is active again, even if its card lingers until the refresh lands.
			if (openCall) {
				replyQueue.leave(openCall.id);
				setLeavingId(openCall.id);
			} else replyQueue.interrupt();
			return openCall?.id ?? null;
		},
		onSuccess: (result, { action }) => {
			if (action === "switch") setFocusId(result.id);
			// A held call hung up from the queue shows its recap like any call that ended.
			if (action === "hang up") close(result);
		},
		onError: (_error, _variables, outgoing) => {
			// The switch didn't happen: the call that was open still is.
			if (outgoing) replyQueue.activate(outgoing);
		},
		// A 409 means the queue moved on (the caller withdrew, the shift ended): the refresh shows it.
		onSettled: async () => {
			await refresh();
			setLeavingId(null);
		},
	});
	const queueError =
		queueAction.error instanceof ApiError && queueAction.error.status === 409
			? "That call has moved on."
			: queueAction.error
				? "Couldn't reach that call."
				: null;
	const queueProps = {
		entries,
		minutesPerTurn: status.data?.clock_step ?? showcase.clockStep,
		onLine: openCall !== null,
		onLineWith: openCall ? nameOf(openCall.character) : null,
		// A failed switch reports when its own queue refresh landed (onSettled awaits it before the switch rejects), so
		// the indicator restores focus once that refresh has rendered.
		onSwitch: (entry: QueueEntry): Promise<SwitchOutcome> => {
			// The outgoing call stops taking input at once, before the handoff renders (onMutate runs later).
			if (openCall) replyQueue.leave(openCall.id);
			return queueAction
				.mutateAsync({ entry, action: "switch" })
				.then(() => ({ switched: true as const }))
				.catch(() => ({
					switched: false as const,
					refreshedAt: callsReadAt(),
				}));
		},
		onDecline: (entry: QueueEntry) =>
			queueAction.mutate({ entry, action: "decline" }),
		onHangUp: (entry: QueueEntry) =>
			queueAction.mutate({ entry, action: "hang up" }),
		busyId: queueAction.isPending
			? queueAction.variables.entry.conversation_id
			: null,
	};

	if (status.isError && !status.data)
		return (
			<div className="p-6">
				<p className="text-red-700">This run couldn't be loaded.</p>
				{onPlayAgain && (
					<button
						type="button"
						onClick={onPlayAgain}
						className="mt-3 rounded bg-gray-900 px-4 py-2 text-white hover:bg-gray-700"
					>
						Start a new run
					</button>
				)}
			</div>
		);

	return (
		<div className="@container flex min-w-0 flex-col gap-5 p-4 sm:p-6">
			<header className="flex flex-col gap-3">
				{status.data ? (
					<Clock status={status.data} world={world.data} showcase={showcase} />
				) : (
					<p className="text-gray-500">Loading…</p>
				)}
				{showcase.facts && <Facts facts={showcase.facts(world.data)} />}
				{showcase.advance && status.data && !ended && (
					<AdvanceClock
						label={showcase.advance.label(world.data)}
						pending={advance.isPending}
						failed={advance.isError || advance.data?.status === "rejected"}
						onAdvance={() => {
							if (showcase.advance) advance.mutate(showcase.advance.type);
						}}
					/>
				)}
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
						replyQueue={replyQueue}
						leavingId={leavingId}
						nameOf={nameOf}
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
						<p className="text-red-700">Couldn't reach the call service.</p>
					)}
				</div>
				<aside className="flex min-w-0 flex-col gap-5">
					{showcase.decisionImpact && (
						<DecisionImpact
							readImpact={showcase.decisionImpact}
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
					)}
					<section aria-label="Waiting">
						<h2 className="text-xs font-semibold uppercase tracking-wide text-gray-600">
							Waiting for you
						</h2>
						{entries.length === 0 ? (
							<p className="mt-1 text-gray-500">No one.</p>
						) : (
							<QueueList {...queueProps} />
						)}
						{queueError && (
							<p className="mt-1 text-sm text-red-700">{queueError}</p>
						)}
					</section>
					<Reachable
						reachable={calls.data?.reachable ?? []}
						calling={call.isPending ? (call.variables ?? null) : null}
						onCall={(uid) => call.mutate(uid)}
					/>
					{showcase.rooms && (
						<Rooms
							rooms={world.data ? showcase.rooms(world.data) : undefined}
						/>
					)}
					<Decisions sentences={decisions} />
				</aside>
			</div>
			<CallAnnouncer text={alerts.announcement} />
			<CallQueueIndicator
				focusFallback={playColumn}
				queueReadAt={Math.max(calls.dataUpdatedAt, calls.errorUpdatedAt)}
				{...queueProps}
				rings={alerts.rings}
				muted={alerts.muted}
				onToggleMute={alerts.toggleMute}
				error={queueError}
			/>
		</div>
	);
}

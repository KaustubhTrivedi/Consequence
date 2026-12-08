// The right half of judge mode: the live world graph of one Timeline, with the selected decision shown as
// a causal path (the Action, the Events it caused, the entities they changed) and a caption that ties it to
// what happened on the left. A header says which Scenario and step the shift is on, and the current call
// (who is on the line, what they're linked to, any open Proposal) stays lit while the rest dims.

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { ClientWorldGraph } from "#/components/graph/ClientWorldGraph";
import { playKey } from "#/components/scenarioSession";
import {
	fetchCalls,
	fetchConversation,
	fetchHistory,
	fetchTimeline,
	fetchWorld,
} from "#/lib/api";
import { queueEntries } from "#/lib/callQueue";
import {
	actorName,
	causalDepth,
	causalOverlay,
	describeChange,
	exchangeLine,
	firstMaterialEffect,
	goneLinks,
	judgeStages,
} from "#/showcase/hotel";
import type { Showcase } from "#/showcase/registry";
import {
	type CallsRefetch,
	callsAtTurn,
	nextCallsRefetch,
	queueCaption,
	queueIds,
} from "./callQueue";
import { matchJudgeSnapshot, snapshotRetryTarget } from "./judgeSnapshot";
import {
	type LiveCall,
	litIds,
	mergeGraphs,
	type PendingOffer,
	positionHeader,
} from "./position";
import { useCascadePlayback } from "./useCascadePlayback";

const controlClass =
	"rounded border px-2 py-0.5 hover:bg-gray-100 aria-disabled:cursor-default aria-disabled:opacity-40 aria-disabled:hover:bg-transparent";

export function JudgeGraph({
	timelineId,
	showcase,
	sentences,
	offer,
	onLine,
}: {
	timelineId: string;
	showcase: Showcase;
	/** The decisions' own sentences by Action id, as the trainee heard them. */
	sentences: Record<string, string>;
	/** The Proposal the current call has open, as the play view last reported it. */
	offer: PendingOffer | null;
	/** The call going on now, as the play pane shows it. */
	onLine: LiveCall | null;
}) {
	const status = useQuery({
		queryKey: [...playKey(timelineId), "status"],
		queryFn: () => fetchTimeline(timelineId),
	});
	// Keyed on the call and the Proposal themselves, so a new transcript line or a repeated offer doesn't
	// rebuild the graph.
	const callId = onLine?.id;
	const callCharacter = onLine?.character;
	const callStatus = onLine?.status;
	const currentCall = useMemo(
		() =>
			callId && callCharacter && callStatus
				? { id: callId, character: callCharacter, status: callStatus }
				: null,
		[callId, callCharacter, callStatus],
	);
	const offerKey = offer ? JSON.stringify(offer) : "";
	// biome-ignore lint/correctness/useExhaustiveDependencies: the offer is compared by content.
	const openOffer = useMemo(() => offer, [offerKey]);
	const world = useQuery({
		queryKey: [...playKey(timelineId), "world"],
		queryFn: () => fetchWorld(timelineId),
	});
	const history = useQuery({
		queryKey: [...playKey(timelineId), "history"],
		queryFn: () => fetchHistory(timelineId),
	});
	const matched = useMemo(
		() => matchJudgeSnapshot(timelineId, world.data, history.data),
		[timelineId, world.data, history.data],
	);
	const [lastMatched, setLastMatched] = useState(matched);
	if (matched && matched !== lastMatched) setLastMatched(matched);
	const candidate = matched ?? lastMatched;
	const worldTurn = world.data?.turn;
	const historyTurn = history.data
		? (history.data.turns.at(-1)?.number ?? 0)
		: undefined;
	const { refetch: refetchWorld } = world;
	const { refetch: refetchHistory } = history;
	const fetching =
		world.fetchStatus !== "idle" || history.fetchStatus !== "idle";
	const syncError = world.isError || history.isError;
	const mismatch =
		world.data && history.data && !matched
			? `${world.data.timeline_id}:${worldTurn}/${history.data.timeline_id}:${historyTurn}`
			: null;
	const [retry, setRetry] = useState({ mismatch, attempts: 0 });
	if (retry.mismatch !== mismatch) setRetry({ mismatch, attempts: 0 });
	const retryTarget =
		mismatch === null
			? null
			: snapshotRetryTarget(worldTurn, historyTurn, retry.attempts);

	useEffect(() => {
		if (fetching || syncError || retryTarget === null) return;
		// Keep the last consistent view while the older response catches up.
		const timer = setTimeout(() => {
			setRetry({ ...retry, attempts: retry.attempts + 1 });
			if (retryTarget !== "history")
				void refetchWorld({ cancelRefetch: false });
			if (retryTarget !== "world")
				void refetchHistory({ cancelRefetch: false });
		}, 350);
		return () => clearTimeout(timer);
	}, [fetching, refetchHistory, refetchWorld, retry, retryTarget, syncError]);

	const retrySync = () => {
		if (fetching) return;
		setRetry({ mismatch, attempts: 0 });
		void refetchWorld({ cancelRefetch: false });
		void refetchHistory({ cancelRefetch: false });
	};

	// The arrows select an Action from the matched history. Earlier Actions use the live world's
	// surviving graph, so the selected Turn and the live world Turn are labelled separately.
	const [pinned, setPinned] = useState<number | null>(null);
	const latest = (candidate?.turns.length ?? 0) - 1;
	const nextIndex = pinned === null ? latest : Math.min(pinned, latest);

	const conversationId =
		candidate?.turns[nextIndex]?.action.conversation_id ?? null;
	const call = useQuery({
		queryKey: [...playKey(timelineId), "conversation", conversationId],
		queryFn: () => fetchConversation(conversationId as string),
		enabled: conversationId !== null,
		staleTime: Number.POSITIVE_INFINITY,
	});
	const nextConversation =
		conversationId !== null && call.data?.id === conversationId
			? call.data
			: null;
	const callSettled = conversationId === null || call.isSuccess || call.isError;
	const ready = useMemo(
		() =>
			candidate && callSettled
				? {
						snapshot: candidate,
						index: nextIndex,
						conversation: nextConversation,
					}
				: null,
		[candidate, callSettled, nextIndex, nextConversation],
	);
	// Hold the graph, caption and playback Turn together until its Conversation settles.
	const [lastShown, setLastShown] = useState(ready);
	if (ready && ready !== lastShown) setLastShown(ready);
	const view = ready ?? lastShown;
	const shown = view?.snapshot;
	const index = view?.index ?? -1;
	const turn = shown?.turns[index];
	const conversation = view?.conversation ?? null;
	const following = index === (shown?.turns.length ?? 0) - 1;

	const overlay = useMemo(
		() =>
			shown && turn
				? causalOverlay(
						turn,
						conversation,
						shown.world,
						showcase.describeAction,
					)
				: null,
		[shown, turn, conversation, showcase],
	);
	const stages = useMemo(
		() =>
			shown && turn && overlay ? judgeStages(turn, overlay, shown.world) : [],
		[shown, turn, overlay],
	);
	// The current exchange stays lit under the ripple, and moves with each new call and offer.
	const position = useMemo(
		() =>
			shown
				? showcase.exchangeFocus(currentCall, openOffer, shown.world)
				: null,
		[shown, currentCall, openOffer, showcase],
	);
	const playback = useCascadePlayback(turn?.action.id ?? null, stages.length);
	const stage = stages[playback.active];
	// The current exchange plus the ripple so far; the camera follows this, never a caller waiting across the scenario.
	// The ripple's stages win over the call: what a later stage lights stays dark until it plays.
	const exchange = useMemo(
		() => litIds(position?.highlight ?? [], stages, playback.active),
		[position, stages, playback.active],
	);
	// The callers kept waiting in the call queue (ringing or on hold), read with the play screen's own query.
	const calls = useQuery({
		queryKey: [...playKey(timelineId), "calls"],
		queryFn: () => fetchCalls(timelineId),
	});
	// An ended shift's queue is empty on the server.
	// Paired with the snapshot on screen, so the caption and lit callers never get ahead of the ripple.
	const shownTurn = shown?.world.turn;
	// A queue read before the Turn on screen is read again, so it doesn't stay hidden until the next refresh.
	// Bounded per Turn gap, and not while the query is failing: an outage doesn't turn into a request loop.
	const { refetch: refetchCalls } = calls;
	const callsTurn = calls.data?.turn;
	const callsFetching = calls.fetchStatus !== "idle";
	const callsFailed = calls.isError;
	const lastRefetch = useRef<CallsRefetch | null>(null);
	useEffect(() => {
		const next = nextCallsRefetch(lastRefetch.current, {
			callsTurn,
			shownTurn,
			fetching: callsFetching,
			failed: callsFailed,
		});
		if (!next) return;
		lastRefetch.current = next;
		void refetchCalls({ cancelRefetch: false });
	}, [callsFetching, callsFailed, callsTurn, shownTurn, refetchCalls]);
	const waiting = useMemo(
		() => queueEntries(callsAtTurn(calls.data, shownTurn) ?? undefined),
		[calls.data, shownTurn],
	);
	const waitingCaption = queueCaption(
		waiting,
		status.data?.clock_step ?? showcase.clockStep,
	);
	const graph = useMemo(() => {
		if (!shown) return null;
		const merged = mergeGraphs(
			showcase.graph(shown.world, { byKind: true }),
			overlay ?? { nodes: [], edges: [] },
			position ?? { nodes: [], edges: [] },
		);
		const path = new Set([
			...stages.flatMap((step) => step.highlight),
			...(position?.highlight ?? []),
		]);
		// Nodes on the path also name their kind, so colour is never the only cue.
		const nodes = merged.nodes.map((n) =>
			path.has(n.id) && n.kind && !n.label.startsWith(n.kind)
				? { ...n, label: `${n.kind} · ${n.label}` }
				: n,
		);
		return { nodes, edges: merged.edges };
	}, [shown, overlay, position, stages, showcase]);
	// The current exchange and the ripple, with the waiting and held callers lit beside them. Every one of them follows
	// the same staging rule: what a later stage lights (a caller's impatience included) stays dark until it plays.
	const highlighted = useMemo(() => {
		const drawn = new Set(graph?.nodes.map((n) => n.id));
		return litIds(
			[...(position?.highlight ?? []), ...queueIds(waiting, drawn)],
			stages,
			playback.active,
		);
	}, [graph, position, stages, playback.active, waiting]);
	// The zoom follows the exchange and the ripple alone, so a caller waiting across the scenario doesn't pull the camera away.
	const focusIds = useMemo(() => {
		const nodes = new Set(graph?.nodes.map((n) => n.id));
		return exchange.filter((id) => nodes.has(id));
	}, [graph, exchange]);

	const sentence =
		turn && shown
			? (sentences[turn.action.id] ??
				`${actorName(turn.action.actor, shown.world)}: ${showcase.describeAction(turn.action, shown.world)}`)
			: null;
	const effect = stage && firstMaterialEffect(stage.events);
	const caption =
		stage && effect
			? `${stage.label} · ${effect.summary}`
			: turn && `Decision recorded on Turn ${turn.number}.`;
	const activeEvents = new Set(stage?.events.map((event) => event.id));
	const list = useRef<HTMLOListElement>(null);
	const firstActiveEvent = stage?.events[0]?.id;
	useEffect(() => {
		const panel = list.current;
		if (!panel) return;
		const active = panel.querySelector<HTMLElement>('[data-active="true"]');
		panel.scrollTop = firstActiveEvent ? (active?.offsetTop ?? 0) : 0;
	}, [firstActiveEvent]);

	const gone =
		turn && shown && playback.atEnd ? goneLinks(turn, shown.world) : [];

	const header = positionHeader(status.data, showcase.judge.scenarioFallback);
	return (
		<div className="flex h-full min-h-0 flex-col">
			<header className="border-b bg-gray-50 px-4 py-2">
				<h2 className="font-semibold">
					{header ?? showcase.judge.loadingWorld}
				</h2>
				{shown && (
					<p className="text-sm text-gray-700">
						{exchangeLine(
							currentCall,
							openOffer,
							shown.world,
							showcase.describeAction,
						)}
					</p>
				)}
			</header>
			<section
				aria-label="Selected decision"
				className="flex flex-col gap-2 border-b bg-white px-4 py-3"
			>
				{shown && turn && sentence ? (
					<>
						<div className="flex flex-wrap items-center gap-x-3 gap-y-1">
							<p className="text-xs font-semibold uppercase tracking-wide text-gray-500">
								{following ? "Latest decision" : "Earlier decision"} · Turn{" "}
								{turn.number}
								{!following && ` · Live world: Turn ${shown.world.turn}`}
							</p>
							<span className="ml-auto flex items-center gap-1 text-xs">
								<button
									type="button"
									aria-label="Earlier decision"
									disabled={index <= 0}
									onClick={() => setPinned(index - 1)}
									className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-40"
								>
									◀
								</button>
								<span className="tabular-nums text-gray-600">
									{index + 1} / {shown.turns.length}
								</span>
								<button
									type="button"
									aria-label="Later decision"
									disabled={following}
									// Reaching the newest Turn follows again, so the next decision is shown as it commits.
									onClick={() =>
										setPinned(
											index + 1 >= shown.turns.length - 1 ? null : index + 1,
										)
									}
									className="rounded border px-2 py-0.5 hover:bg-gray-100 disabled:opacity-40"
								>
									▶
								</button>
								{!following && (
									<button
										type="button"
										onClick={() => setPinned(null)}
										className="rounded bg-gray-900 px-2 py-0.5 text-white hover:bg-gray-700"
									>
										Latest
									</button>
								)}
							</span>
						</div>
						<p className="text-lg font-semibold leading-snug">{sentence}</p>
						{conversation && (
							<p className="text-sm text-gray-600">
								{showcase.judge.callWith}{" "}
								{actorName(conversation.character, shown.world)}
							</p>
						)}
						<div className="flex flex-wrap items-center gap-2 text-xs">
							<ol
								aria-label="Cascade stages"
								className="mr-auto flex flex-wrap gap-1"
							>
								{stages.map((step, stepIndex) => (
									<li
										key={step.label}
										aria-current={
											stepIndex === playback.active ? "step" : undefined
										}
										className="rounded border border-transparent px-1.5 py-0.5 aria-[current=step]:border-teal-700 aria-[current=step]:bg-teal-50 aria-[current=step]:font-bold"
									>
										{stepIndex + 1}. {step.label}
									</li>
								))}
							</ol>
							{stages.length > 1 && (
								<>
									<button
										type="button"
										onClick={playback.replay}
										className={controlClass}
									>
										{playback.reducedMotion ? "Restart from stage 1" : "Replay"}
									</button>
									<button
										type="button"
										onClick={playback.atEnd ? undefined : playback.next}
										aria-disabled={playback.atEnd}
										className={controlClass}
									>
										Next stage
									</button>
									<button
										type="button"
										aria-label="Show all Cascade stages"
										onClick={playback.atEnd ? undefined : playback.showAll}
										aria-disabled={playback.atEnd}
										className={controlClass}
									>
										Show all
									</button>
								</>
							)}
						</div>
					</>
				) : !syncError && mismatch === null ? (
					<p className="text-sm text-gray-600">
						{!shown ? showcase.judge.loadingWorld : showcase.judge.empty}
					</p>
				) : null}
				{(syncError || mismatch !== null) && (
					<div className="flex items-center gap-2 text-xs text-amber-900">
						<output>
							{syncError
								? shown
									? "Couldn't refresh the graph."
									: "Couldn't load the graph."
								: fetching || retryTarget !== null
									? "Graph out of sync. Retrying…"
									: "Graph still out of sync."}
						</output>
						<button
							type="button"
							onClick={retrySync}
							aria-disabled={fetching}
							className={controlClass}
						>
							Retry
						</button>
					</div>
				)}
				<p
					aria-live="polite"
					aria-atomic="true"
					className="text-sm font-medium text-teal-800"
				>
					{caption}
				</p>
				{waitingCaption && (
					<p className="text-sm text-amber-900">{waitingCaption}</p>
				)}
				{shown && turn && (
					<>
						{turn.cascade.length > 0 && (
							<ol
								ref={list}
								aria-label="Consequences"
								className="relative flex max-h-28 flex-col gap-0.5 overflow-y-auto text-sm text-gray-700"
							>
								{turn.cascade.map((event) => (
									<li
										key={event.id}
										data-active={activeEvents.has(event.id) || undefined}
										className="data-[active=true]:bg-teal-50 data-[active=true]:font-bold"
										style={{
											paddingLeft: `${Math.min(causalDepth(event, turn.cascade), 4) * 14}px`,
										}}
									>
										<span className="text-gray-400">
											{activeEvents.has(event.id)
												? "→ "
												: causalDepth(event, turn.cascade) > 0
													? "↳ "
													: "• "}
										</span>
										{event.summary}
									</li>
								))}
							</ol>
						)}
						{gone.length > 0 && (
							<p className="text-xs text-amber-800">
								{showcase.judge.staleWorld}{" "}
								{gone.map((c) => describeChange(c, shown.world)).join("; ")}.
							</p>
						)}
					</>
				)}
			</section>
			<div className="relative min-h-[26rem] flex-1">
				{graph && (
					<ClientWorldGraph
						nodes={graph.nodes}
						edges={graph.edges}
						bands={showcase.graphBands(graph.nodes, true)}
						highlighted={highlighted}
						// Zoom to the lit path so its labels are readable; with no decision, show the whole graph.
						focus={focusIds}
						// With a decision selected, only its path keeps its labels.
						dimUnlit
						// Labels are small next to the default row gap: tight rows let the zoom make them readable.
						rowGap={30}
						columnGap={100}
					/>
				)}
			</div>
			<ul
				aria-label="Legend"
				className="flex flex-wrap gap-x-4 gap-y-1 border-t bg-white px-4 py-2 text-xs"
			>
				{showcase.legend(true).map((item) => (
					<li key={item.label} className="flex items-center gap-1">
						<span
							className="inline-block h-3 w-3 rounded-full"
							style={{ background: item.color }}
						/>
						{item.label}
					</li>
				))}
				<li className="flex items-center gap-1 text-gray-600">
					{showcase.judge.legendNote}
				</li>
			</ul>
		</div>
	);
}

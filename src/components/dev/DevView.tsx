import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import {
	createContext,
	Fragment,
	useContext,
	useEffect,
	useMemo,
	useRef,
	useState,
} from "react";
import { ComparePanel } from "#/components/ComparePanel";
import {
	AgreedInCall,
	CallControls,
	ConversationPanel,
	conversationKey,
} from "#/components/ConversationPanel";
import { ClientWorldGraph } from "#/components/graph/ClientWorldGraph";
import { ScenarioStart } from "#/components/play/ScenarioStart";
import { playKey, useScenarioSession } from "#/components/scenarioSession";
import {
	type Accepted,
	type ActionResult,
	ApiError,
	type CascadeEvent,
	type DivergingEvent,
	type EntityView,
	type Explanation,
	fetchComparison,
	fetchExplanation,
	fetchHistory,
	fetchRun,
	fetchScore,
	fetchSuggestions,
	fetchTimeline,
	fetchWorld,
	forkTimeline,
	type History,
	PARTICIPANT,
	type Rejected,
	type RejectedRecord,
	type RunView,
	type Score,
	type SuggestedAction,
	submitAction,
	type TimelineNode,
	type TimelineStatus,
	type TranslateResult,
	type TurnRecord,
	translateText,
	type WorldView,
} from "#/lib/api";
import {
	actorName,
	describeChance,
	describeChange,
	performedBy,
} from "#/showcase/hotel";

import { getShowcase } from "#/showcase/registry";
import { DEFAULT_SCENARIO, type ScenarioSearch } from "#/showcase/scenarios";

const DevShowcase = createContext(getShowcase(DEFAULT_SCENARIO));

export function DevView({
	scenario,
	timeline,
	onStarted,
}: ScenarioSearch & { onStarted: (search: ScenarioSearch) => void }) {
	const session = useScenarioSession({ scenario, timeline }, onStarted);
	return timeline ? (
		<DevShowcase.Provider value={session.showcase}>
			<WorldScreen
				key={timeline}
				timelineId={timeline}
				scenario={session.name}
				title={session.title}
			/>
		</DevShowcase.Provider>
	) : (
		<ScenarioStart mode="dev" session={session} />
	);
}

function WorldScreen({
	timelineId,
	scenario,
	title,
}: {
	timelineId: string;
	scenario: string;
	title: string;
}) {
	const showcase = useContext(DevShowcase);
	const navigate = useNavigate({ from: "/dev" });
	const world = useQuery({
		queryKey: ["world", timelineId],
		queryFn: () => fetchWorld(timelineId),
	});
	const status = useQuery({
		queryKey: [...playKey(timelineId), "status"],
		queryFn: () => fetchTimeline(timelineId),
	});
	const suggestions = useQuery({
		queryKey: ["suggestions", timelineId],
		queryFn: () => fetchSuggestions(timelineId),
	});
	const history = useQuery({
		queryKey: ["history", timelineId],
		queryFn: () => fetchHistory(timelineId),
	});
	const runId = status.data?.run_id;
	const run = useQuery({
		queryKey: ["run", runId],
		queryFn: () => fetchRun(runId as string),
		enabled: runId !== undefined,
	});
	const queryClient = useQueryClient();
	const fork = useMutation({
		mutationFn: (atTurn: number) => forkTimeline(timelineId, atTurn),
		onSuccess: async (forked) => {
			await queryClient.invalidateQueries({ queryKey: ["run", forked.run_id] });
			navigate({ search: { scenario, timeline: forked.timeline_id } });
		},
	});
	const score = useQuery({
		queryKey: ["score", timelineId],
		queryFn: () => fetchScore(timelineId),
	});
	const [selectedId, setSelectedId] = useState<string | null>(null);
	const [selectedObjective, setSelectedObjective] = useState<string | null>(
		null,
	);
	const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
	// The Timeline being compared with this one, and the diverging Event picked in the comparison.
	const [compareWith, setCompareWith] = useState<string | null>(null);
	const [divergingEvent, setDivergingEvent] = useState<DivergingEvent | null>(
		null,
	);
	// Which side of the comparison the graph shows: this Timeline (A) or the one compared with (B).
	const [viewingB, setViewingB] = useState(false);
	const comparison = useQuery({
		queryKey: ["compare", timelineId, compareWith],
		queryFn: () => fetchComparison(timelineId, compareWith as string),
		enabled: compareWith !== null,
	});
	const worldB = useQuery({
		queryKey: ["world", compareWith],
		queryFn: () => fetchWorld(compareWith as string),
		enabled: compareWith !== null && viewingB,
	});
	const scoreB = useQuery({
		queryKey: ["score", compareWith],
		queryFn: () => fetchScore(compareWith as string),
		enabled: compareWith !== null,
	});
	// The comparison sits at the top of the side panel, but Compare is clicked further down it.
	// Bring the top into view so the Score difference shows without scrolling.
	const asideRef = useRef<HTMLElement>(null);
	useEffect(() => {
		if (compareWith) asideRef.current?.scrollTo({ top: 0 });
	}, [compareWith]);
	// Switching Timelines starts afresh: nothing selected, no comparison, no diverging Event.
	// biome-ignore lint/correctness/useExhaustiveDependencies: reset only when the Timeline changes
	useEffect(() => {
		setSelectedId(null);
		setSelectedObjective(null);
		setSelectedEventId(null);
		setCompareWith(null);
		setDivergingEvent(null);
		setViewingB(false);
		setOutcome(null);
	}, [timelineId]);
	const explanation = useQuery({
		queryKey: ["explain", selectedEventId],
		queryFn: () => fetchExplanation(selectedEventId as string),
		enabled: selectedEventId !== null,
	});
	const [outcome, setOutcome] = useState<ActionResult | null>(null);
	const cascade = outcome?.status === "accepted" ? outcome : null;
	const submit = useMutation({
		mutationFn: ({
			action,
			inputText,
			actor,
			conversationId,
			offerId,
		}: {
			action: Pick<SuggestedAction, "type" | "params">;
			inputText?: string | null;
			// A Proposal confirmed from a call: who performs it, the Conversation it was agreed in, and its card.
			actor?: string;
			conversationId?: string;
			offerId?: string;
		}) =>
			submitAction(
				timelineId,
				action,
				inputText,
				actor,
				conversationId,
				offerId,
			),
		onError: async (error, { offerId }) => {
			if (!(offerId && error instanceof ApiError && error.status === 409))
				return;
			await Promise.all([
				queryClient.invalidateQueries({
					queryKey: conversationKey(timelineId),
				}),
				queryClient.invalidateQueries({ queryKey: ["history", timelineId] }),
			]);
		},
		onSuccess: async (result) => {
			// Rejected attempts are on record too, so history changes either way.
			await queryClient.invalidateQueries({
				queryKey: ["history", timelineId],
			});
			// A refusal of an agreement adds a note to the call's Transcript.
			await queryClient.invalidateQueries({
				queryKey: conversationKey(timelineId),
			});
			if (result.status === "accepted") {
				// Refetch first so the highlighted ids exist in the graph when they are applied.
				await queryClient.invalidateQueries({
					queryKey: ["world", timelineId],
				});
				await queryClient.invalidateQueries({
					queryKey: ["suggestions", timelineId],
				});
				await queryClient.invalidateQueries({
					queryKey: [...playKey(timelineId), "status"],
				});
				await queryClient.invalidateQueries({
					queryKey: ["score", timelineId],
				});
				// An open comparison against this Timeline is now out of date too.
				await queryClient.invalidateQueries({
					queryKey: ["compare", timelineId],
				});
				await queryClient.invalidateQueries({ queryKey: ["run"] });
			}
			setSelectedEventId(null);
			setOutcome(result);
		},
	});

	const ended = status.data?.status === "ended";

	// Query data is referentially stable between renders, so the layout is too.
	const compared =
		compareWith && comparison.data?.b === compareWith ? comparison.data : null;
	// The graph shows the other side of the comparison while B is toggled on.
	const shownWorld = compared && viewingB ? worldB.data : world.data;
	const selected = shownWorld?.entities.find((e) => e.id === selectedId);
	// Selecting a node adds to the Cascade highlight instead of replacing it.
	// A selected Event's causal chain takes over from the latest Cascade.
	const chosen =
		selectedEventId && explanation.data?.event_id === selectedEventId
			? explanation.data
			: null;
	// A selected Score line shows the Events behind its points, over everything else.
	const scoreLine = score.data?.lines.find(
		(l) => l.objective === selectedObjective,
	);
	// The Action behind the highlighted causal chain or latest Cascade. A Character's Action is
	// drawn with its PERFORMED_BY edge to the Character.
	const shownAction =
		scoreLine || divergingEvent || compared
			? null
			: (chosen?.action ??
				(cascade
					? history.data?.turns.find((t) => t.action.id === cascade.action_id)
							?.action
					: null) ??
				null);
	const performer = useMemo(
		() =>
			shownWorld
				? performedBy(shownAction, shownWorld, showcase.describeAction)
				: null,
		[shownAction, shownWorld, showcase],
	);
	const graph = useMemo(() => {
		if (!shownWorld) return null;
		const base = showcase.graph(shownWorld);
		return performer
			? {
					nodes: [...base.nodes, performer.node],
					edges: [...base.edges, performer.edge],
				}
			: base;
	}, [shownWorld, performer, showcase]);
	const highlighted = useMemo(() => {
		// A diverging Event may come from the other Timeline, so keep only ids this graph has.
		const known = new Set([
			...(shownWorld?.entities.map((e) => e.id) ?? []),
			...(shownWorld?.relationships.map((r) => r.id) ?? []),
		]);
		const ids =
			scoreLine?.highlight ??
			chosen?.highlight ??
			divergingEvent?.highlight.filter((id) => known.has(id)) ??
			(viewingB ? compared?.highlight_b : compared?.highlight_a) ??
			cascade?.highlight ??
			[];
		const withPerformer = performer
			? [performer.node.id, performer.edge.id, ...ids]
			: ids;
		return selectedId && !withPerformer.includes(selectedId)
			? [...withPerformer, selectedId]
			: withPerformer;
	}, [
		performer,
		scoreLine,
		chosen,
		divergingEvent,
		compared,
		cascade,
		selectedId,
		shownWorld,
		viewingB,
	]);
	const timelineName = (id: string) =>
		run.data?.timelines.find((t) => t.id === id)?.name ?? id;
	const entityName = (id: string) => {
		const entity = world.data?.entities.find((e) => e.id === id);
		return typeof entity?.props.name === "string" ? entity.props.name : id;
	};

	return (
		<div className="flex h-screen flex-col">
			<header className="flex flex-wrap items-center gap-4 border-b px-4 py-3 text-sm">
				<span className="font-semibold">{title}</span>
				<Link to="/" className="underline">
					All scenarios
				</Link>
				<span className="text-gray-500">Timeline {timelineId}</span>
				{status.data && <ClockStatus status={status.data} world={world.data} />}
				<CallControls
					timelineId={timelineId}
					scenario={scenario}
					ended={ended}
				/>
				<span className="ml-auto flex gap-3">
					{showcase.legend().map((item) => (
						<span key={item.label} className="flex items-center gap-1">
							<span
								className="inline-block h-3 w-3 rounded-full"
								style={{ background: item.color }}
							/>
							{item.label}
						</span>
					))}
				</span>
			</header>
			<div className="flex flex-1 overflow-hidden">
				<div className="relative flex-1">
					{world.isPending && (
						<p className="p-4 text-gray-500">Loading the world…</p>
					)}
					{world.isError && (
						<p className="p-4 text-red-600">
							Could not load the world: {world.error.message}
						</p>
					)}
					{graph && (
						<ClientWorldGraph
							nodes={graph.nodes}
							edges={graph.edges}
							bands={showcase.graphBands(graph.nodes)}
							highlighted={highlighted}
							onNodeClick={setSelectedId}
						/>
					)}
				</div>
				<ConversationPanel
					timelineId={timelineId}
					scenario={scenario}
					confirming={submit.isPending}
					describe={(proposal) =>
						world.data
							? showcase.describeAction(proposal, world.data)
							: proposal.type.replaceAll("_", " ")
					}
					onConfirm={async (proposal, conversationId) => {
						await submit.mutateAsync({
							action: { type: proposal.type, params: proposal.params },
							// The validated Action is the record; the call's context is AGREED_IN and the Transcript.
							inputText: null,
							actor: proposal.actor,
							conversationId,
							offerId: proposal.offer_id,
						});
					}}
				/>
				<aside
					ref={asideRef}
					className="w-80 space-y-6 overflow-y-auto border-l p-4 text-sm"
				>
					{compareWith && comparison.isPending && (
						<p className="text-gray-500">Comparing…</p>
					)}
					{compareWith && comparison.isError && (
						<p className="text-red-600">
							Could not compare: {comparison.error.message}
						</p>
					)}
					{compared && (
						<div className="flex gap-2">
							{(["a", "b"] as const).map((side) => (
								<button
									key={side}
									type="button"
									aria-pressed={viewingB === (side === "b")}
									onClick={() => setViewingB(side === "b")}
									className={`flex-1 rounded border px-2 py-1 ${viewingB === (side === "b") ? "bg-gray-900 text-white" : "hover:bg-gray-100"}`}
								>
									Show {timelineName(side === "a" ? compared.a : compared.b)}
								</button>
							))}
						</div>
					)}
					{viewingB && worldB.isError && (
						<p className="text-red-600">
							Could not load the other Timeline: {worldB.error.message}
						</p>
					)}
					{compared && scoreB.isPending && (
						<p className="text-xs text-gray-500">Ranking by Score…</p>
					)}
					{compared && scoreB.isError && (
						<p className="text-xs text-red-600">
							Couldn't rank the differences by Score: {scoreB.error.message}
						</p>
					)}
					{compared && (
						<ComparePanel
							key={compareWith}
							comparison={compared}
							scoreA={score.data}
							scoreB={scoreB.data}
							nameOf={timelineName}
							entityName={entityName}
							selectedEventId={divergingEvent?.id ?? null}
							onSelectEvent={(event) => {
								setSelectedObjective(null);
								setSelectedEventId(null);
								setDivergingEvent(event);
							}}
							onClose={() => {
								setCompareWith(null);
								setDivergingEvent(null);
								setViewingB(false);
							}}
						/>
					)}
					<section>
						<h2 className="mb-2 font-semibold">Suggested actions</h2>
						{ended && (
							<p className="text-gray-500">
								This Timeline has ended, so no more actions are accepted.
							</p>
						)}
						{!ended && suggestions.data?.length === 0 && (
							<p className="text-gray-500">Nothing to suggest.</p>
						)}
						<div className="flex flex-col gap-2">
							{(ended ? [] : suggestions.data)?.map((s) => (
								<button
									key={`${s.type}:${JSON.stringify(s.params)}`}
									type="button"
									disabled={submit.isPending}
									onClick={() => {
										submit.mutate({ action: s });
									}}
									className="rounded border px-3 py-1.5 text-left hover:bg-gray-100 disabled:opacity-50"
								>
									{s.label}
								</button>
							))}
						</div>
						{submit.isError && (
							<p className="mt-2 text-red-600" role="alert">
								{submit.error instanceof ApiError
									? (submit.error.detail ?? submit.error.message)
									: submit.error.message}
							</p>
						)}
					</section>
					{!ended && world.data && (
						<FreeTextAction
							timelineId={timelineId}
							world={world.data}
							submitting={submit.isPending}
							onConfirm={(action, inputText) =>
								submit.mutate({ action, inputText })
							}
						/>
					)}
					{score.isError && (
						<p className="text-red-600">
							Could not load the Score: {score.error.message}
						</p>
					)}
					{score.data && (
						<ScorePanel
							score={score.data}
							history={history.data}
							ended={ended}
							selectedObjective={selectedObjective}
							onSelect={(objective) => {
								setSelectedEventId(null);
								setSelectedObjective(objective);
							}}
						/>
					)}
					{run.data && (
						<TimelineTree
							run={run.data}
							currentId={timelineId}
							onSwitch={(id) =>
								navigate({ search: { scenario, timeline: id } })
							}
							comparingId={compareWith}
							onCompare={(id) => {
								setDivergingEvent(null);
								setViewingB(false);
								setCompareWith(id);
							}}
						/>
					)}
					{outcome?.status === "rejected" && (
						<RejectionNotice rejection={outcome} />
					)}
					{cascade && world.data && (
						<CascadePanel cascade={cascade} world={world.data} />
					)}
					{history.data && world.data && (
						<HistoryPanel
							history={history.data}
							world={world.data}
							selectedEventId={selectedEventId}
							onSelectEvent={(id) => {
								setSelectedObjective(null);
								setSelectedEventId(id);
							}}
							onFork={(turn) => fork.mutate(turn)}
							forking={fork.isPending}
						/>
					)}
					{fork.isError && (
						<p className="text-red-600">Could not fork: {fork.error.message}</p>
					)}
					{selectedEventId && world.data && (
						<ExplanationPanel
							scenario={scenario}
							explanation={chosen}
							error={explanation.isError}
							world={world.data}
						/>
					)}
					<section>
						{selected ? (
							<EntityDetails entity={selected} />
						) : (
							<p className="text-gray-500">Click an entity to see its state.</p>
						)}
					</section>
				</aside>
			</div>
		</div>
	);
}

/** Type a decision in plain language, review the Translator's reading, then confirm or discard. */
function FreeTextAction({
	timelineId,
	world,
	submitting,
	onConfirm,
}: {
	timelineId: string;
	world: WorldView;
	submitting: boolean;
	onConfirm: (
		action: Pick<SuggestedAction, "type" | "params">,
		inputText: string,
	) => void;
}) {
	const showcase = useContext(DevShowcase);
	const [text, setText] = useState("");
	const [reading, setReading] = useState<{
		text: string;
		result: TranslateResult;
	} | null>(null);
	const translate = useMutation({
		mutationFn: (input: string) => translateText(timelineId, input),
		onSuccess: (result, input) => setReading({ text: input, result }),
	});
	const unavailable =
		translate.error instanceof ApiError && translate.error.status === 503;
	// Too many requests from this client: the server says when to try again. The typed text stays.
	const limited =
		translate.error instanceof ApiError && translate.error.status === 429;
	const proposal =
		reading?.result.status === "proposal" ? reading.result : null;

	return (
		<section>
			<h2 className="mb-2 font-semibold">Or say what you want to do</h2>
			<form
				className="flex flex-col gap-2"
				onSubmit={(e) => {
					e.preventDefault();
					if (!text.trim()) return;
					setReading(null);
					translate.mutate(text.trim());
				}}
			>
				<textarea
					value={text}
					onChange={(e) => setText(e.target.value)}
					rows={2}
					placeholder="e.g. Move the Lee family somewhere dry"
					className="rounded border px-2 py-1"
				/>
				<button
					type="submit"
					disabled={translate.isPending || !text.trim()}
					className="self-start rounded border px-3 py-1.5 hover:bg-gray-100 disabled:opacity-50"
				>
					{translate.isPending ? "Reading…" : "Interpret"}
				</button>
			</form>
			{unavailable && (
				<p className="mt-2 text-gray-600">
					Natural-language actions are unavailable right now. Suggested actions
					still work.
				</p>
			)}
			{limited && (
				<p className="mt-2 text-amber-800">
					{translate.error instanceof ApiError && translate.error.detail
						? translate.error.detail
						: "Too many requests. Try again in a minute."}
				</p>
			)}
			{translate.isError && !unavailable && !limited && (
				<p className="mt-2 text-red-600">{translate.error.message}</p>
			)}
			{reading?.result.status === "cannot_map" && (
				<p className="mt-2 text-amber-800">
					Please rephrase. {reading.result.message}
				</p>
			)}
			{reading && proposal && (
				<div className="mt-3 rounded border border-amber-300 bg-amber-50 p-3">
					<p className="text-xs uppercase tracking-wide text-gray-500">
						I understood
					</p>
					<p className="font-medium">{proposal.paraphrase}</p>
					<p className="mt-1 text-gray-700">
						{showcase.describeAction(proposal, world)}
					</p>
					<div className="mt-3 flex gap-2">
						<button
							type="button"
							disabled={submitting}
							onClick={() => {
								onConfirm(proposal, reading.text);
								setReading(null);
								setText("");
							}}
							className="rounded bg-gray-900 px-3 py-1.5 text-white disabled:opacity-50"
						>
							Confirm
						</button>
						<button
							type="button"
							onClick={() => setReading(null)}
							className="rounded border px-3 py-1.5 hover:bg-white"
						>
							Cancel
						</button>
					</div>
				</div>
			)}
		</section>
	);
}

/** The current deadline, or why the Timeline ended. */
function ClockStatus({
	status,
	world,
}: {
	status: TimelineStatus;
	world?: WorldView;
}) {
	const showcase = useContext(DevShowcase);
	return (
		<span className="flex items-center gap-2">
			<span className="font-mono font-semibold">T+{status.sim_time} min</span>
			{status.status === "ended" ? (
				<span className="rounded bg-gray-900 px-2 py-0.5 text-white">
					Ended: {status.end_reason}
				</span>
			) : showcase.clockDetail ? (
				<span className="text-gray-500">
					{showcase.clockDetail(status, world)}
				</span>
			) : null}
		</span>
	);
}

/** The Score by Objective once the Timeline has ended (a provisional total before). Click a line to see its evidence on the graph. */
function ScorePanel({
	score,
	history,
	ended,
	selectedObjective,
	onSelect,
}: {
	score: Score;
	history: History | undefined;
	ended: boolean;
	selectedObjective: string | null;
	onSelect: (objective: string | null) => void;
}) {
	const summaries = new Map(
		history?.turns.flatMap((t) => t.cascade.map((e) => [e.id, e.summary])) ??
			[],
	);
	return (
		<section>
			<h2 className="mb-2 font-semibold">
				{ended ? "Score" : "Score so far"}: {score.total} / {score.max}
				{score.provisional && (
					<span className="ml-2 text-xs font-normal text-gray-500">
						provisional
					</span>
				)}
			</h2>
			{ended && (
				<ul className="space-y-2">
					{score.lines.map((line) => {
						const open = line.objective === selectedObjective;
						return (
							<li key={line.objective}>
								<button
									type="button"
									aria-pressed={open}
									onClick={() => onSelect(open ? null : line.objective)}
									className={`w-full rounded border px-2 py-1.5 text-left hover:bg-amber-50 ${open ? "border-amber-400 bg-amber-100" : ""}`}
								>
									<span className="flex justify-between font-medium">
										<span>{line.objective}</span>
										<span className="font-mono">
											{line.points} / {line.max}
										</span>
									</span>
									<span className="block text-gray-600">
										{line.explanation}
									</span>
								</button>
								{open && (
									<ul className="mt-1 list-disc space-y-0.5 pl-6 text-xs text-gray-700">
										{line.evidence.length === 0 && (
											<li>No Events behind this line.</li>
										)}
										{line.evidence.map((id) => (
											<li key={id}>{summaries.get(id) ?? id}</li>
										))}
									</ul>
								)}
							</li>
						);
					})}
				</ul>
			)}
		</section>
	);
}

function RejectedAttempts({
	attempts,
	world,
}: {
	attempts: RejectedRecord[];
	world: WorldView;
}) {
	const showcase = useContext(DevShowcase);
	return (
		<>
			{attempts.map((r) => (
				<li key={r.id} className="border-l-2 border-red-300 pl-3 text-red-800">
					<p>
						Rejected
						{r.actor !== PARTICIPANT && ` (${actorName(r.actor, world)})`}:{" "}
						{showcase.describeAction(r, world)}
					</p>
					<p className="text-xs">{r.reasons.join("; ")}</p>
				</li>
			))}
		</>
	);
}

function HistoryPanel({
	history,
	world,
	selectedEventId,
	onSelectEvent,
	onFork,
	forking,
}: {
	history: History;
	world: WorldView;
	selectedEventId: string | null;
	onSelectEvent: (eventId: string) => void;
	onFork: (turn: number) => void;
	forking: boolean;
}) {
	const showcase = useContext(DevShowcase);
	if (history.turns.length === 0 && history.rejected_after.length === 0) {
		return null;
	}
	return (
		<section>
			<h2 className="mb-2 font-semibold">History</h2>
			<button
				type="button"
				disabled={forking}
				onClick={() => onFork(0)}
				className="mb-2 text-xs text-blue-700 underline disabled:opacity-50"
			>
				Try a different decision from the very beginning
			</button>
			<ol className="space-y-3">
				{history.turns.map((turn: TurnRecord) => (
					<Fragment key={turn.number}>
						<RejectedAttempts attempts={turn.rejected_before} world={world} />
						<li className="border-l-2 border-gray-300 pl-3">
							<p className="font-medium">
								Turn {turn.number}
								{turn.action.actor !== PARTICIPANT &&
									` (${actorName(turn.action.actor, world)})`}
								: {showcase.describeAction(turn.action, world)}
							</p>
							<ul className="mt-1 space-y-1">
								{turn.cascade.map((event) => (
									<li key={event.id}>
										<button
											type="button"
											aria-pressed={event.id === selectedEventId}
											onClick={() => onSelectEvent(event.id)}
											className={`w-full rounded px-2 py-1 text-left hover:bg-amber-50 ${event.id === selectedEventId ? "bg-amber-100" : ""}`}
										>
											{event.summary}
											<ChanceNote event={event} />
										</button>
									</li>
								))}
							</ul>
							<button
								type="button"
								disabled={forking}
								onClick={() => onFork(turn.number)}
								className="mt-1 text-xs text-blue-700 underline disabled:opacity-50"
							>
								Try a different decision from here
							</button>
						</li>
					</Fragment>
				))}
				<RejectedAttempts attempts={history.rejected_after} world={world} />
			</ol>
		</section>
	);
}

/** The Run's Timelines as an indented tree; click one to switch to it. */
function TimelineTree({
	run,
	currentId,
	onSwitch,
	comparingId,
	onCompare,
}: {
	run: RunView;
	currentId: string;
	onSwitch: (timelineId: string) => void;
	comparingId: string | null;
	onCompare: (timelineId: string) => void;
}) {
	if (run.timelines.length < 2) return null;
	const rows: { node: TimelineNode; depth: number }[] = [];
	const walk = (parent: string | null, depth: number) => {
		for (const node of run.timelines.filter((t) => t.parent_id === parent)) {
			rows.push({ node, depth });
			walk(node.id, depth + 1);
		}
	};
	walk(null, 0);
	return (
		<section>
			<h2 className="mb-2 font-semibold">Timelines</h2>
			<ul className="space-y-1">
				{rows.map(({ node, depth }) => (
					<li
						key={node.id}
						className="flex items-center gap-1"
						style={{ paddingLeft: depth * 12 }}
					>
						<button
							type="button"
							aria-current={node.id === currentId}
							onClick={() => onSwitch(node.id)}
							className={`min-w-0 flex-1 rounded px-2 py-1 text-left hover:bg-gray-100 ${node.id === currentId ? "bg-gray-200 font-medium" : ""}`}
						>
							{node.name}
							<span className="text-xs text-gray-500">
								{node.fork_turn !== null && ` (from turn ${node.fork_turn})`} ·
								turn {node.turn}
								{node.status === "ended" && ", ended"}
							</span>
						</button>
						{node.id !== currentId && (
							<button
								type="button"
								aria-pressed={node.id === comparingId}
								onClick={() => onCompare(node.id)}
								className={`rounded border px-2 py-0.5 text-xs hover:bg-gray-100 ${node.id === comparingId ? "border-amber-400 bg-amber-100" : ""}`}
							>
								Compare
							</button>
						)}
					</li>
				))}
			</ul>
		</section>
	);
}

function ExplanationPanel({
	scenario,
	explanation,
	error,
	world,
}: {
	scenario: string;
	explanation: Explanation | null;
	error: boolean;
	world: WorldView;
}) {
	const showcase = useContext(DevShowcase);
	if (error)
		return <p className="text-red-600">Could not explain that event.</p>;
	if (!explanation) return <p className="text-gray-500">Tracing the cause…</p>;
	return (
		<section>
			<h2 className="mb-2 font-semibold">Why did this happen?</h2>
			<ol className="space-y-3">
				<li className="border-l-2 border-gray-900 pl-3">
					<p className="font-medium">
						{showcase.describeAction(explanation.action, world)}
					</p>
					<p className="text-xs text-gray-500">
						{explanation.action.actor === PARTICIPANT
							? "Your action"
							: `Performed by ${actorName(explanation.action.actor, world)}`}
					</p>
					{explanation.action.conversation_id && (
						<AgreedInCall
							conversationId={explanation.action.conversation_id}
							scenario={scenario}
						/>
					)}
					{explanation.action.input_text && (
						<p className="text-xs text-gray-500">
							“{explanation.action.input_text}”
						</p>
					)}
				</li>
				{explanation.chain.map((event) => (
					<li key={event.id} className="border-l-2 border-amber-400 pl-3">
						<p className="font-medium">{event.summary}</p>
						<ChanceNote event={event} />
						<ul className="text-gray-600">
							{event.changes.map((c) => (
								<li
									key={`${event.id}-${c.kind}-${c.entity}-${c.property}-${String(c.before)}-${String(c.after)}`}
								>
									{describeChange(c, world)}
								</li>
							))}
						</ul>
					</li>
				))}
			</ol>
		</section>
	);
}

function RejectionNotice({ rejection }: { rejection: Rejected }) {
	return (
		<section
			role="alert"
			className="rounded border border-red-300 bg-red-50 p-3 text-red-800"
		>
			<h2 className="mb-1 font-semibold">Action rejected</h2>
			<ul className="list-disc pl-4">
				{rejection.reasons.map((reason) => (
					<li key={reason}>{reason}</li>
				))}
			</ul>
			<p className="mt-2 text-xs">
				The world is unchanged. The attempt is on record.
			</p>
		</section>
	);
}

function CascadePanel({
	cascade,
	world,
}: {
	cascade: Accepted;
	world: WorldView;
}) {
	return (
		<section>
			<h2 className="mb-2 font-semibold">
				What happened (turn {cascade.turn})
			</h2>
			<ol className="space-y-3">
				{cascade.cascade.map((event, i) => {
					const causeStep = cascade.cascade.findIndex(
						(e) => e.id === event.cause,
					);
					return (
						<li key={event.id} className="border-l-2 border-amber-400 pl-3">
							<p className="font-medium">
								{i + 1}. {event.summary}
							</p>
							<ChanceNote event={event} />
							<p className="text-xs text-gray-500">
								{causeStep < 0
									? cascade.actor === PARTICIPANT
										? "caused by your action"
										: `caused by ${actorName(cascade.actor, world)}'s action`
									: `because of step ${causeStep + 1}`}
							</p>
							<ul className="text-gray-600">
								{event.changes.map((c) => (
									<li
										key={`${event.id}-${c.kind}-${c.entity}-${c.property}-${String(c.before)}-${String(c.after)}`}
									>
										{describeChange(c, world)}
									</li>
								))}
							</ul>
						</li>
					);
				})}
			</ol>
		</section>
	);
}

function ChanceNote({ event }: { event: CascadeEvent }) {
	if (event.chance.length === 0) return null;
	return (
		<span className="block text-xs text-purple-700">
			{event.chance.map((c) => `${c.label}: ${describeChance(c)}`).join("; ")}
		</span>
	);
}

function EntityDetails({ entity }: { entity: EntityView }) {
	return (
		<div>
			<p className="text-xs uppercase tracking-wide text-gray-500">
				{entity.label}
			</p>
			<h2 className="mb-3 text-lg font-semibold">
				{String(entity.props.name ?? entity.id)}
			</h2>
			<dl className="grid grid-cols-2 gap-x-2 gap-y-1">
				{Object.entries(entity.props)
					.filter(([key]) => key !== "name")
					.sort(([a], [b]) => a.localeCompare(b))
					.map(([key, value]) => (
						<div key={key} className="contents">
							<dt className="text-gray-500">{key.replaceAll("_", " ")}</dt>
							<dd>{JSON.stringify(value)}</dd>
						</div>
					))}
			</dl>
		</div>
	);
}

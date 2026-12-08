// Conversations with the Scenario's Characters. Talking takes no Turn and changes nothing in the world:
// an agreement appears as a Proposal card, and only confirming it submits an Action.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import {
	ConversationReplyAudio,
	ConversationVoiceControls,
	useConversationVoice,
	useReplyQueue,
} from "#/components/ConversationVoice";
import {
	ApiError,
	answerConversation,
	type CharacterSummary,
	type Conversation,
	type ConversationProposal,
	closeConversation,
	declineConversation,
	fetchCapabilities,
	fetchCharacters,
	fetchConversation,
	fetchCurrentConversation,
	MAX_LINE_CHARS,
	notAgreed,
	notAgreedText,
	openConversation,
	PARTICIPANT,
	playScriptedNext,
	SYSTEM,
	sayToCharacter,
} from "#/lib/api";

export const conversationKey = (timelineId: string) => [
	"conversation",
	timelineId,
];

function useCharacters(scenario: string) {
	return useQuery({
		queryKey: ["characters", scenario],
		queryFn: () => fetchCharacters(scenario),
		staleTime: Number.POSITIVE_INFINITY,
	});
}

export function useCurrentConversation(timelineId: string) {
	return useQuery({
		queryKey: conversationKey(timelineId),
		queryFn: () => fetchCurrentConversation(timelineId),
	});
}

/** One "Call" button per Character. Disabled while a call is open or ringing, or once the Timeline has ended. */
export function CallControls({
	timelineId,
	scenario,
	ended,
}: {
	timelineId: string;
	scenario: string;
	ended: boolean;
}) {
	const characters = useCharacters(scenario);
	const current = useCurrentConversation(timelineId);
	const queryClient = useQueryClient();
	const open = useMutation({
		mutationFn: (character: string) => openConversation(timelineId, character),
		onSuccess: (conversation) =>
			queryClient.setQueryData(conversationKey(timelineId), conversation),
		// A 409 means a call is already open: show it.
		onError: () =>
			queryClient.invalidateQueries({ queryKey: conversationKey(timelineId) }),
	});
	const callOpen = Boolean(current.data);
	const { reset } = open;
	// Once the call is over, an earlier "already open" error no longer applies.
	useEffect(() => {
		if (!callOpen) reset();
	}, [callOpen, reset]);
	if (!characters.data?.length) return null;
	const busy = Boolean(current.data) || open.isPending || ended;
	return (
		<span className="flex items-center gap-2">
			{characters.data.map((c) => (
				<button
					key={c.uid}
					type="button"
					disabled={busy}
					title={
						ended
							? "This Timeline has ended"
							: current.data?.status === "ringing"
								? "A call is ringing"
								: current.data
									? "A call is already open"
									: undefined
					}
					onClick={() => open.mutate(c.uid)}
					className="rounded border px-2 py-1 hover:bg-gray-100 disabled:opacity-50"
				>
					Call {c.name}
				</button>
			))}
			{open.isError && (
				<span className="text-red-600">
					{open.error instanceof ApiError && open.error.detail
						? open.error.detail
						: open.error.message}
				</span>
			)}
		</span>
	);
}

/** Confirms a Proposal: submits it as `proposal.actor`, linked to the Conversation it was agreed in. */
export type ConfirmProposal = (
	proposal: ConversationProposal,
	conversationId: string,
) => Promise<void>;

/** The Action a Proposal would submit, in the showcase's words, as the Translator's card shows it. */
export type DescribeProposal = (proposal: ConversationProposal) => string;

/**
 * The ringing or open call, docked beside the graph: Answer and Decline while it rings, then the
 * Transcript, a typed line, Proposal cards and hang up. A call that closed (hung up, Character ended, exchange cap) stays on screen with its recap,
 * closed, until the Participant dismisses it, so its last reply can be read and heard. Renders nothing
 * between calls.
 */
export function ConversationPanel({
	timelineId,
	scenario,
	onConfirm,
	confirming,
	describe,
}: {
	timelineId: string;
	scenario: string;
	onConfirm: ConfirmProposal;
	confirming: boolean;
	describe: DescribeProposal;
}) {
	const replyQueue = useReplyQueue(timelineId);
	const current = useCurrentConversation(timelineId);
	const characters = useCharacters(scenario);
	// The call that just closed, kept with its recap until dismissed or another call comes in.
	const [endedCall, setEndedCall] = useState<Conversation | null>(null);
	// A call dismissed once its recap showed. Until the current-call refetch drops it, the cache still holds
	// its open copy, which must not bring the panel back.
	const [dismissedId, setDismissedId] = useState<string | null>(null);
	const live =
		current.data && current.data.id !== dismissedId ? current.data : undefined;
	// The last call seen live. If it stops being current without the panel having kept it (the Timeline
	// ended, or it closed elsewhere), it is fetched so its recap shows for every close route. A declined or
	// missed call was never talked in, so it stays hidden.
	const [seen, setSeen] = useState<Conversation | null>(null);
	// The call whose recap fetch has finished, whatever it found.
	const [settledId, setSettledId] = useState<string | null>(null);
	// The call whose recap fetch failed. It stays on screen, closed, with a retry, until it is dismissed.
	const [failedId, setFailedId] = useState<string | null>(null);
	if (live && live !== seen) setSeen(live);
	const vanished =
		!live && !endedCall && seen?.status === "open" && settledId !== seen.id
			? seen
			: null;
	// The closed call whose recap is still to fetch: one that vanished, or one the panel kept closed without
	// a recap (the Character ended it in a reply). Both go through the same fetch and retry.
	const pending =
		vanished ??
		(endedCall && endedCall.recap === null && settledId !== endedCall.id
			? endedCall
			: null);
	useEffect(() => {
		if (live && live.id !== endedCall?.id) {
			setEndedCall(null);
			return;
		}
		if (!pending || failedId === pending.id) return;
		const id = pending.id;
		let cancelled = false;
		fetchConversation(id)
			.then((call) => {
				if (cancelled) return;
				if (call.status === "closed" && call.outcome === "answered")
					setEndedCall(call);
				setSettledId(id);
			})
			.catch(() => {
				if (!cancelled) setFailedId(id);
			});
		return () => {
			cancelled = true;
		};
	}, [live, endedCall, pending, failedId]);
	// Until the refetch lands, `live` may still be the open copy of the call that just closed, and a call
	// that stopped being current stays on screen, shown closed, so the panel doesn't blink out and back.
	const conversation =
		endedCall && live?.id === endedCall.id
			? endedCall
			: (live ??
				endedCall ??
				(vanished ? { ...vanished, status: "closed" as const } : null));
	if (!conversation) return null;
	const character = characters.data?.find(
		(c) => c.uid === conversation.character,
	);
	if (conversation.status === "ringing")
		return (
			<IncomingCall
				key={conversation.id}
				timelineId={timelineId}
				conversation={conversation}
				character={character}
			/>
		);
	return (
		<OpenCall
			replyQueue={replyQueue}
			key={conversation.id}
			timelineId={timelineId}
			conversation={conversation}
			character={character}
			onConfirm={onConfirm}
			confirming={confirming}
			describe={describe}
			onEnded={setEndedCall}
			recapFailed={pending !== null && failedId === pending.id}
			onRetryRecap={() => setFailedId(null)}
			onDismiss={() => {
				setEndedCall(null);
				// It is done with: don't bring it back as a call that vanished, or from a stale cached copy.
				setSettledId(conversation.id);
				setDismissedId(conversation.id);
			}}
		/>
	);
}

function IncomingCall({
	timelineId,
	conversation,
	character,
}: {
	timelineId: string;
	conversation: Conversation;
	character: CharacterSummary | undefined;
}) {
	const name = character?.name ?? conversation.character;
	const queryClient = useQueryClient();
	const pickUp = useMutation({
		mutationFn: (answer: boolean) =>
			answer
				? answerConversation(conversation.id)
				: declineConversation(conversation.id),
		onSuccess: (updated) => {
			// Answered: the panel becomes the open call. Declined: it closes and the panel goes away.
			queryClient.setQueryData(
				conversationKey(timelineId),
				updated.status === "closed" ? null : updated,
			);
			// A decline ends a call, so the next waiting Character may ring at once: read it again.
			if (updated.status === "closed")
				queryClient.invalidateQueries({
					queryKey: conversationKey(timelineId),
				});
		},
		// A 409 means the call stopped ringing elsewhere.
		onError: () =>
			queryClient.invalidateQueries({ queryKey: conversationKey(timelineId) }),
	});
	return (
		<aside
			aria-label={`Incoming call from ${name}`}
			className="flex w-80 flex-col gap-3 border-l p-4 text-sm"
		>
			<div className="flex items-center gap-2">
				<span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-500" />
				<span className="font-semibold">{name} is calling</span>
			</div>
			{conversation.opening_reason && (
				<p className="text-gray-600">{conversation.opening_reason}</p>
			)}
			<div className="flex gap-2">
				<button
					type="button"
					disabled={pickUp.isPending}
					onClick={() => pickUp.mutate(true)}
					className="rounded bg-green-600 px-3 py-1 text-white hover:bg-green-700 disabled:opacity-50"
				>
					Answer
				</button>
				<button
					type="button"
					disabled={pickUp.isPending}
					onClick={() => pickUp.mutate(false)}
					className="rounded bg-red-600 px-3 py-1 text-white hover:bg-red-700 disabled:opacity-50"
				>
					Decline
				</button>
			</div>
			<p className="text-gray-500">
				Talking takes no game time. A declined call is recorded.
			</p>
			{pickUp.isError && (
				<p className="text-red-600">
					{pickUp.error instanceof ApiError && pickUp.error.detail
						? pickUp.error.detail
						: pickUp.error.message}
				</p>
			)}
		</aside>
	);
}

function OpenCall({
	timelineId,
	replyQueue,
	conversation,
	character,
	onConfirm,
	confirming,
	describe,
	onEnded,
	recapFailed,
	onRetryRecap,
	onDismiss,
}: {
	timelineId: string;
	replyQueue: ReturnType<typeof useReplyQueue>;
	conversation: Conversation;
	character: CharacterSummary | undefined;
	onConfirm: ConfirmProposal;
	confirming: boolean;
	describe: DescribeProposal;
	/** The call closed (hung up, Character ended, or out of exchanges): keep it on screen with its recap. */
	onEnded: (closed: Conversation) => void;
	/** The call closed elsewhere and its recap couldn't be fetched: offer to fetch it again. */
	recapFailed: boolean;
	onRetryRecap: () => void;
	onDismiss: () => void;
}) {
	const closed = conversation.status === "closed";
	const name = character?.name ?? conversation.character;
	const [text, setText] = useState("");
	// The latest unconfirmed agreement. Dismissing it, confirming it or saying something new discards it.
	const [proposal, setProposal] = useState<ConversationProposal | null>(null);
	// The microphone closes with the call; the last reply stays playable.
	const voice = useConversationVoice(conversation.id, !closed, replyQueue);
	const queryClient = useQueryClient();
	const refetch = () =>
		queryClient.invalidateQueries({ queryKey: conversationKey(timelineId) });
	// True while capabilities are being re-read after a say 503, so the panel falls back to scripted mode
	// at once and leaves it only if the server reports the Character LLM available again.
	const [recheck, setRecheck] = useState(false);
	const say = useMutation({
		mutationFn: (line: string) => sayToCharacter(conversation.id, line),
		onMutate: () => {
			setProposal(null);
			return voice.replySignal();
		},
		onSuccess: async (result, line, turn) => {
			// Keep a draft typed while the reply was pending.
			setText((draft) => (draft.trim() === line ? "" : draft));
			setProposal(result.proposal);
			voice.playReply(result.reply, false, turn);
			// The call closed with this exchange: show it closed at once, with the lines just said. The panel
			// fetches its recap, with a retry if that fails.
			if (result.ended)
				onEnded({
					...conversation,
					status: "closed",
					close_reason: result.close_reason,
					recap: null,
					transcript: [
						...conversation.transcript,
						{ speaker: PARTICIPANT, text: line },
						{ speaker: conversation.character, text: result.reply },
					],
				});
			await refetch();
		},
		// A 409 means the call closed elsewhere, or moved on (a refused agreement's note, or another exchange)
		// while this line was in flight; a 429, too many requests from this client. Either way the line wasn't
		// saved: give it back (it may have been spoken) to say again.
		onError: async (error, line) => {
			if (error instanceof ApiError && error.status === 503) {
				// The cap may have been reached (or the key removed) since capabilities were read: read them again.
				setRecheck(true);
				try {
					await queryClient.fetchQuery({
						queryKey: ["capabilities"],
						queryFn: ({ signal }) => fetchCapabilities(signal),
						staleTime: 0,
					});
				} catch {
					// Unreachable: stay in scripted mode until capabilities can be read.
				} finally {
					setRecheck(false);
				}
				return;
			}
			if (!(error instanceof ApiError && [409, 429].includes(error.status)))
				return;
			setText((draft) => (draft.trim() ? draft : line));
			if (error.status === 409) refetch();
		},
	});
	const hangUp = useMutation({
		mutationFn: () => closeConversation(conversation.id),
		// Keep the closed call on screen with its recap until it is dismissed.
		onSuccess: onEnded,
		onSettled: refetch,
	});
	const unavailable = say.error instanceof ApiError && say.error.status === 503;
	// Scripted mode: no Character LLM (capabilities), or the say endpoint said 503. A "Next" button plays the
	// committed script instead of free speech; its agreements are Proposals like any other.
	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilities(signal),
		staleTime: 30_000,
	});
	const scripted = capabilities.data?.character_llm === false || recheck;
	// Once capabilities report the Character LLM back after it was off, the old 503 no longer applies.
	const llmUp = capabilities.data?.character_llm;
	const wasDown = useRef(false);
	// biome-ignore lint/correctness/useExhaustiveDependencies: react only to the capability flipping.
	useEffect(() => {
		if (llmUp === false) wasDown.current = true;
		else if (llmUp === true && wasDown.current) {
			wasDown.current = false;
			if (unavailable) say.reset();
		}
	}, [llmUp]);
	// Exchanges of the script left after the last one played, for this call. Unknown until one plays.
	const [remaining, setRemaining] = useState<{
		id: string;
		count: number;
	} | null>(null);
	const next = useMutation({
		mutationFn: () => playScriptedNext(conversation.id),
		onMutate: voice.replySignal,
		// The card stays until a played exchange replaces it: a refused Next (script done, call moved on)
		// must not lose an agreement that was never confirmed.
		onSuccess: async (result, _variables, turn) => {
			setProposal(result.proposal);
			setRemaining({ id: conversation.id, count: result.remaining });
			// A reply whose agreement was never offered (the call moved on first) isn't spoken as if agreed.
			if (!result.agreement_not_offered)
				voice.playReply(result.reply, true, turn);
			await refetch();
		},
		// A 409: the call closed or moved on elsewhere. Reload it; the error's own words are shown.
		onError: (error) => {
			if (error instanceof ApiError && error.status === 409) refetch();
		},
	});
	const scriptDone = remaining?.id === conversation.id && remaining.count === 0;
	const movedOn = say.error instanceof ApiError && say.error.status === 409;
	const limited = say.error instanceof ApiError && say.error.status === 429;
	const end = useRef<HTMLLIElement>(null);
	const lines = conversation.transcript.length;
	// biome-ignore lint/correctness/useExhaustiveDependencies: scroll whenever a line is added or sent.
	useEffect(() => {
		end.current?.scrollIntoView({ block: "end" });
	}, [lines, say.isPending, next.isPending, proposal]);

	const send = (input: string) => {
		const line = input.trim();
		if (!line || say.isPending || hangUp.isPending) return;
		voice.cancelRecording();
		say.mutate(line);
	};

	return (
		<aside
			aria-label={`Call with ${name}`}
			className="flex w-80 flex-col border-l text-sm"
		>
			<div className="flex items-center gap-2 border-b px-4 py-3">
				<span
					className={`inline-block h-2 w-2 rounded-full ${closed ? "bg-gray-400" : "bg-green-600"}`}
				/>
				<span className="font-semibold">
					{closed
						? `The call with ${name} has ended`
						: `On a call with ${name}`}
				</span>
				{closed ? (
					<button
						type="button"
						onClick={onDismiss}
						className="ml-auto rounded border px-3 py-1 hover:bg-gray-100"
					>
						Close
					</button>
				) : (
					<button
						type="button"
						disabled={hangUp.isPending}
						onClick={() => {
							voice.cancelRecording();
							hangUp.mutate();
						}}
						className="ml-auto rounded bg-red-600 px-3 py-1 text-white hover:bg-red-700 disabled:opacity-50"
					>
						Hang up
					</button>
				)}
			</div>
			<ol className="flex-1 space-y-3 overflow-y-auto p-4">
				{lines === 0 && !say.isPending && (
					<li className="text-gray-500">
						{scripted
							? `Press Next to hear the scripted call with ${name}. Talking takes no game time.`
							: `Say something to ${name}. Talking takes no game time.`}
					</li>
				)}
				{conversation.transcript.map((line, i) =>
					line.speaker === SYSTEM ? (
						// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
						<li key={i} className="text-center text-xs text-gray-500 italic">
							{line.text}
						</li>
					) : (
						<TranscriptEntry
							// The Transcript only grows, so a line's position is stable.
							// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
							key={i}
							speaker={line.speaker === PARTICIPANT ? "You" : name}
							text={line.text}
							mine={line.speaker === PARTICIPANT}
							// Only a saved outcome: an offered line here may still have its card up.
							note={
								notAgreed(line, true) ? notAgreedText(line.refusal) : undefined
							}
						/>
					),
				)}
				{/* Once the call is shown closed its final lines are in the list: no pending row for them. */}
				{say.isPending && !closed && (
					<>
						<TranscriptEntry speaker="You" text={say.variables} mine />
						<li className="text-gray-500">{name} is replying…</li>
					</>
				)}
				{proposal && !closed && !say.isPending && !next.isPending && (
					<li>
						<ProposalCard
							proposal={proposal}
							action={describe(proposal)}
							who={
								proposal.actor === PARTICIPANT ? "You agree" : `${name} agrees`
							}
							confirming={confirming}
							onConfirm={async () => {
								try {
									await onConfirm(proposal, conversation.id);
								} catch (error) {
									// The in-flight request may fail before recording. Keep the card for a retry.
									if (
										error instanceof ApiError &&
										error.status === 409 &&
										error.detail === "This offer is being redeemed."
									)
										return;
								}
								setProposal((current) =>
									current?.offer_id === proposal.offer_id ? null : current,
								);
							}}
							onDismiss={() => setProposal(null)}
						/>
					</li>
				)}
				<li ref={end} />
			</ol>
			<ConversationReplyAudio
				voice={voice}
				thinking={!closed && say.isPending}
			/>
			{closed && !conversation.recap && recapFailed && (
				<section
					aria-label="Call recap"
					className="flex items-center gap-2 border-t p-4"
				>
					<p className="text-red-600">Couldn't load the recap.</p>
					<button
						type="button"
						onClick={onRetryRecap}
						className="ml-auto rounded border px-3 py-1 hover:bg-gray-100"
					>
						Retry
					</button>
				</section>
			)}
			{closed && conversation.recap && (
				<section aria-label="Call recap" className="border-t p-4">
					<p className="text-xs font-semibold uppercase tracking-wide text-gray-500">
						Recap
					</p>
					<p className="mt-1 whitespace-pre-line">{conversation.recap}</p>
				</section>
			)}
			{!closed && scripted && (
				<div className="flex flex-col gap-2 border-t p-4">
					<p className="text-gray-600">
						Scripted call: no live Character is available, so the lines are
						played from a script.
					</p>
					{scriptDone && (
						<p className="text-gray-600">
							The script has finished. Hang up when ready.
						</p>
					)}
					{next.isError && (
						<p className="text-red-600">
							{next.error instanceof ApiError && next.error.detail
								? next.error.detail
								: next.error.message}
						</p>
					)}
					{hangUp.isError && (
						<p className="text-red-600">
							Could not hang up: {hangUp.error.message}
						</p>
					)}
					<button
						type="button"
						disabled={next.isPending || hangUp.isPending || scriptDone}
						onClick={() => next.mutate()}
						className="self-start rounded border px-3 py-1.5 hover:bg-gray-100 disabled:opacity-50"
					>
						{next.isPending ? "Playing…" : "Next"}
					</button>
				</div>
			)}
			{!closed && !scripted && (
				<form
					className="flex flex-col gap-2 border-t p-4"
					onSubmit={(e) => {
						e.preventDefault();
						send(text);
					}}
				>
					{unavailable && (
						<p className="text-gray-600">
							{say.error instanceof ApiError && say.error.detail
								? say.error.detail
								: "The Character can't reply right now."}
						</p>
					)}
					{movedOn && (
						<p className="text-gray-600">
							The call moved on while you were speaking, so your line wasn't
							sent. It's back in the box: send it again.
						</p>
					)}
					{limited && (
						<p className="text-amber-800">
							{say.error instanceof ApiError && say.error.detail
								? say.error.detail
								: "Too many requests. Try again in a minute."}{" "}
							Your line is back in the box.
						</p>
					)}
					{say.isError && !unavailable && !movedOn && !limited && (
						<p className="text-red-600">
							{say.error instanceof ApiError && say.error.detail
								? say.error.detail
								: say.error.message}
						</p>
					)}
					{hangUp.isError && (
						<p className="text-red-600">
							Could not hang up: {hangUp.error.message}
						</p>
					)}
					<ConversationVoiceControls
						voice={voice}
						busy={say.isPending || hangUp.isPending}
						onTranscript={send}
					/>

					<textarea
						value={text}
						onChange={(e) => setText(e.target.value)}
						onKeyDown={(e) => {
							if (e.key === "Enter" && !e.shiftKey) {
								e.preventDefault();
								send(text);
							}
						}}
						rows={2}
						maxLength={MAX_LINE_CHARS}
						placeholder={`Say something to ${name}`}
						className="rounded border px-2 py-1"
					/>
					<button
						type="submit"
						disabled={say.isPending || !text.trim()}
						className="self-start rounded border px-3 py-1.5 hover:bg-gray-100 disabled:opacity-50"
					>
						{say.isPending ? "Sending…" : "Send"}
					</button>
				</form>
			)}
		</aside>
	);
}

function TranscriptEntry({
	speaker,
	text,
	mine,
	note,
}: {
	speaker: string;
	text: string;
	mine: boolean;
	/** Set when the line's agreement wasn't carried out: the line is struck through and this says why. */
	note?: string;
}) {
	return (
		<li className={mine ? "text-right" : ""}>
			<p className="text-xs uppercase tracking-wide text-gray-500">{speaker}</p>
			<p
				className={`inline-block rounded px-3 py-2 text-left ${mine ? "bg-gray-900 text-white" : "bg-gray-100"} ${note ? "text-gray-500 line-through decoration-gray-400" : ""}`}
			>
				{text}
			</p>
			{note && <p className="text-xs text-amber-800">{note}</p>}
		</li>
	);
}

function ProposalCard({
	proposal,
	action,
	who,
	confirming,
	onConfirm,
	onDismiss,
}: {
	proposal: ConversationProposal;
	/** The Action that Confirm submits, in words. */
	action: string;
	who: string;
	confirming: boolean;
	onConfirm: () => void;
	onDismiss: () => void;
}) {
	return (
		<section
			aria-label="Proposal"
			className="rounded border border-amber-400 bg-amber-50 p-3"
		>
			<p className="text-xs font-semibold uppercase tracking-wide text-amber-800">
				{who}:
			</p>
			<p className="mt-2">{proposal.paraphrase}</p>
			<p className="mb-2 mt-1 text-gray-700">{action}</p>
			<div className="flex gap-2">
				<button
					type="button"
					disabled={confirming}
					onClick={onConfirm}
					className="rounded bg-gray-900 px-3 py-1 text-white hover:bg-gray-700 disabled:opacity-50"
				>
					Confirm
				</button>
				<button
					type="button"
					onClick={onDismiss}
					className="rounded border px-3 py-1 hover:bg-gray-100"
				>
					Dismiss
				</button>
			</div>
		</section>
	);
}

/** "Agreed during the call with <Character>", for an Action linked to a Conversation. */
export function AgreedInCall({
	conversationId,
	scenario,
}: {
	conversationId: string;
	scenario: string;
}) {
	const conversation = useQuery({
		queryKey: ["conversation-by-id", conversationId],
		queryFn: () => fetchConversation(conversationId),
		staleTime: Number.POSITIVE_INFINITY,
	});
	const characters = useCharacters(scenario);
	const uid = conversation.data?.character;
	if (!uid) return null;
	const name = characters.data?.find((c) => c.uid === uid)?.name ?? uid;
	return (
		<p className="text-xs text-gray-500">Agreed during the call with {name}</p>
	);
}

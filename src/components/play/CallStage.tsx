// The calls on the play screen. A ringing call (Answer or Decline), the open call (speak, or type; scripted
// mode when no Character model is available) and, once a call ends, its card with the recap until dismissed.
// An agreement is never a card here: in live play the server commits it from the trainee's words, and in
// scripted mode it is confirmed for them (a proposal: the script is fixed, so there is nothing to weigh).

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import {
	ConversationReplyAudio,
	ConversationVoiceControls,
	useConversationVoice,
	type useReplyQueue,
} from "#/components/ConversationVoice";
import { type PendingOffer, pendingOffer } from "#/components/judge/position";
import {
	ApiError,
	answerConversation,
	type Conversation,
	closeConversation,
	declineConversation,
	fetchCapabilities,
	MAX_LINE_CHARS,
	notAgreed,
	notAgreedText,
	openConversation,
	PARTICIPANT,
	playScriptedNext,
	type ScriptedStop,
	SYSTEM,
	sayToCharacter,
	scriptedStop,
	submitAction,
} from "#/lib/api";
import {
	inputGate,
	retryUnsent,
	scriptFinished,
	takesInput,
	unsettledAgreement,
} from "./callProgress";

function errorText(error: unknown): string {
	if (error instanceof ApiError && error.detail) return error.detail;
	return error instanceof Error ? error.message : "Something went wrong.";
}

/** What the stage needs from the play screen. */
export interface StageProps {
	timelineId: string;
	/** The Timeline's open or ringing call, as the server last said (undefined while loading). */
	ringing: Conversation | null | undefined;
	/** The calls shown as cards, newest first: the open one, then closed ones with their recaps until dismissed. */
	cards: Conversation[];
	/** The screen's one reply queue: switching calls interrupts it, so a held call's reply never plays over the next. */
	replyQueue: ReturnType<typeof useReplyQueue>;
	nameOf: (uid: string) => string;
	/** Re-read everything the light view shows. Resolves once it has. */
	onChanged: () => Promise<unknown>;
	/** A Turn was committed: `sentence` is its line for the decisions list. */
	onDecision: (actionId: string, sentence: string) => void;
	/** The Proposal the last exchange left open in a call, or null (judge mode lights it on the graph). */
	onOffer?: (offer: PendingOffer | null) => void;
	/** This call is over (hung up, or the response said it ended): show it closed, whatever a refresh says. */
	onClosed: (closed: Conversation) => void;
	onDismiss: (id: string) => void;
	/** A call was just answered or placed by the trainee: move focus into it. */
	onFocusCall: (id: string) => void;
	/** The call to move focus into once its card shows. */
	focusId: string | null;
	/** The call the trainee is switching away from: its card takes no input, its microphone closes, and nothing of
	 * it plays while the switch is under way. */
	leavingId?: string | null;
	ended: boolean;
}

export function CallStage(props: StageProps) {
	const { ringing, cards, ended, replyQueue } = props;
	const ring = ringing?.status === "ringing" ? ringing : null;
	const onLine = cards.some((card) => card.status === "open");
	// A new ring is announced once by the play screen's call announcer, not here.
	return (
		<div className="flex min-w-0 flex-col gap-4">
			{ring && (
				<IncomingCall
					key={ring.id}
					conversation={ring}
					name={props.nameOf(ring.character)}
					onChanged={props.onChanged}
					onAnswered={props.onFocusCall}
				/>
			)}
			{cards.map((card) => (
				<CallCard
					key={card.id}
					{...props}
					replyQueue={replyQueue}
					conversation={card}
					name={props.nameOf(card.character)}
				/>
			))}
			{!ring && !onLine && !ended && (
				<section
					aria-label="No call"
					className="rounded border border-dashed bg-white p-6 text-center text-gray-600"
				>
					No one is on the line. Call someone from the list.
				</section>
			)}
		</div>
	);
}

function IncomingCall({
	conversation,
	name,
	onChanged,
	onAnswered,
}: {
	conversation: Conversation;
	name: string;
	onChanged: () => Promise<unknown>;
	onAnswered: (id: string) => void;
}) {
	const pickUp = useMutation({
		mutationFn: (answer: boolean) =>
			answer
				? answerConversation(conversation.id)
				: declineConversation(conversation.id),
		onSuccess: async (call, answer) => {
			if (answer) onAnswered(call.id);
			// Stay pending until the screen has re-read: a decline may bring the next waiting call at once.
			await onChanged();
		},
		// A 409 means the call stopped ringing elsewhere.
		onError: () => onChanged(),
	});
	return (
		<section
			aria-label={`Incoming call from ${name}`}
			className="rounded border-2 border-gray-900 bg-white p-4 sm:p-6"
		>
			<p className="text-xs font-semibold uppercase tracking-wide text-gray-600">
				Incoming call
			</p>
			<h2 className="wrap-anywhere mt-1 text-xl font-semibold">
				{name} is calling
			</h2>
			{conversation.opening_reason && (
				<p className="wrap-anywhere mt-1 text-gray-700">
					{conversation.opening_reason}
				</p>
			)}
			<div className="mt-4 flex gap-2">
				<button
					type="button"
					disabled={pickUp.isPending}
					onClick={() => pickUp.mutate(true)}
					className="rounded bg-gray-900 px-4 py-2 text-white hover:bg-gray-700 disabled:opacity-50"
				>
					Answer
				</button>
				<button
					type="button"
					disabled={pickUp.isPending}
					onClick={() => pickUp.mutate(false)}
					className="rounded border px-4 py-2 hover:bg-gray-100 disabled:opacity-50"
				>
					Decline
				</button>
			</div>
			{pickUp.isError && (
				<p className="mt-3 text-red-700">{errorText(pickUp.error)}</p>
			)}
		</section>
	);
}

/** A line the trainee said that never reached the Character. It is kept until sent, or dropped. */
interface Unsent {
	line: string;
	message: string;
}

/** The call as it stands once an exchange ended it: shown closed at once, its final lines and recap fetched next. */
function closedAfter(
	call: Conversation,
	lines: Conversation["transcript"],
): Conversation {
	return {
		...call,
		status: "closed",
		recap: null,
		close_reason: null,
		transcript: [...call.transcript, ...lines],
	};
}

function CallCard({
	timelineId,
	conversation,
	name,
	focusId,
	onChanged,
	onDecision,
	onOffer,
	onClosed,
	onDismiss,
	onFocusCall,
	replyQueue,
	leavingId,
}: StageProps & {
	conversation: Conversation;
	name: string;
}) {
	const closed = conversation.status === "closed";
	const [text, setText] = useState("");
	// A line that failed to send, kept apart from the draft so a spoken line (or a draft typed since) isn't lost.
	const [unsent, setUnsent] = useState<Unsent | null>(null);
	// The engine's refusal of something just agreed, for a scripted agreement (a spoken one is in the Transcript).
	const [notice, setNotice] = useState("");
	// The transcript line of a scripted agreement the world refused: shown, but not as something that happened.
	const [notCarriedOut, setNotCarriedOut] = useState<number | null>(null);
	// The microphone closes with the call; the last reply stays playable.
	// Being switched away from: as good as closed for input until the switch settles (the card then leaves for the
	// queue, or stays if the switch failed).
	const leaving = leavingId === conversation.id;
	const input = takesInput({ closed, leaving });
	// The card's state as of its latest render, for code that runs after an await (a retry).
	const takesInputNow = useRef(input);
	takesInputNow.current = input;
	// ...and not being left: a switch marks the call away synchronously, before the handoff renders.
	const stillTakesInput = inputGate(takesInputNow, replyQueue, conversation.id);
	const voice = useConversationVoice(conversation.id, input, replyQueue);
	const queryClient = useQueryClient();
	const section = useRef<HTMLElement>(null);

	// After an outage the model may come back: read capabilities now and then until it does.
	const [outage, setOutage] = useState(false);
	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilities(signal),
		staleTime: 30_000,
		refetchInterval: (query) =>
			outage && !closed && query.state.data?.character_llm === false
				? 10_000
				: false,
	});
	const scripted = capabilities.data?.character_llm === false;

	useEffect(() => {
		if (focusId === conversation.id && !closed) section.current?.focus();
	}, [focusId, conversation.id, closed]);

	const say = useMutation({
		mutationFn: (line: string) =>
			sayToCharacter(conversation.id, line, "implicit"),
		onMutate: () => {
			setNotice("");
			setUnsent(null);
			return voice.replySignal();
		},
		onSuccess: async (result, line, turn) => {
			setOutage(false);
			// Keep a draft typed while the reply was pending.
			setText((draft) => (draft.trim() === line ? "" : draft));
			// A call this exchange ended (the Character ended it, or the Turn it committed ended the shift) shows
			// closed at once, with no controls, and the same card keeps the closing reply playing.
			if (result.ended)
				onClosed(
					closedAfter(conversation, [
						{ speaker: PARTICIPANT, text: line },
						{ speaker: conversation.character, text: result.reply },
					]),
				);
			voice.playReply(result.reply, false, turn);
			const commitment = result.commitment;
			if (commitment?.result?.status === "accepted" && commitment.sentence)
				onDecision(commitment.result.action_id, commitment.sentence);
			onOffer?.(pendingOffer(conversation.id, result));
			await onChanged();
		},
		onError: async (error, line) => {
			if (error instanceof ApiError && error.status === 503) {
				setUnsent({
					line,
					message: `${name} can't answer right now, so your line wasn't sent.`,
				});
				// The Character model went away: read capabilities again, so the card falls back to scripted
				// mode if it is, and keeps checking until it is back.
				setOutage(true);
				await queryClient.invalidateQueries({ queryKey: ["capabilities"] });
				return;
			}
			if (error instanceof ApiError && error.status === 409) {
				setUnsent({
					line,
					message:
						"The call moved on while you were speaking, so your line wasn't sent.",
				});
				await onChanged();
				return;
			}
			setUnsent({
				line,
				message: `${errorText(error)} Your line wasn't sent.`,
			});
		},
	});

	// Scripted mode: the next scripted exchange, and its agreement (if any) confirmed through the same
	// validated submit a Proposal card would use.
	const [remaining, setRemaining] = useState<number | null>(null);
	const [stopped, setStopped] = useState<{
		kind: ScriptedStop | "other";
		detail: string;
	} | null>(null);
	const next = useMutation({
		mutationFn: async () => {
			const before = conversation.transcript.length;
			const step = await playScriptedNext(conversation.id);
			const offer = step.proposal;
			if (!offer) return { step, before, result: null, failure: null };
			try {
				const result = await submitAction(
					timelineId,
					{ type: offer.type, params: offer.params },
					null,
					offer.actor,
					conversation.id,
					offer.offer_id,
				);
				return { step, before, result, failure: null };
			} catch (error) {
				return { step, before, result: null, failure: errorText(error) };
			}
		},
		onMutate: () => {
			setNotice("");
			setNotCarriedOut(null);
			setStopped(null);
			return voice.replySignal();
		},
		onSuccess: async ({ step, before, result, failure }, _variables, turn) => {
			setRemaining(step.remaining);
			// A scripted agreement is confirmed at once, so nothing stays open.
			onOffer?.(null);
			const accepted = result?.status === "accepted";
			if (accepted && step.proposal)
				onDecision(result.action_id, `Agreed: ${step.proposal.paraphrase}`);
			if ((!step.proposal && !step.agreement_not_offered) || accepted) {
				// Only an agreement that went through is spoken as agreed.
				if (accepted && result.ended)
					onClosed(
						closedAfter(conversation, [
							{ speaker: PARTICIPANT, text: step.participant },
							{ speaker: conversation.character, text: step.reply },
						]),
					);
				voice.playReply(step.reply, true, turn);
			} else {
				// A repeated step's offering line is already the Transcript's last line.
				setNotCarriedOut(step.repeated ? before - 1 : before + 1);
				setNotice(
					result?.status === "rejected"
						? `Not possible: ${result.reasons.join("; ")}.`
						: `That wasn't agreed: ${failure ?? "it couldn't be confirmed"}`,
				);
			}
			await onChanged();
		},
		// A 409 is the call closing, the script ending, or the script no longer fitting. The kind says which.
		onError: async (error) => {
			const kind = error instanceof ApiError ? scriptedStop(error) : null;
			setStopped({ kind: kind ?? "other", detail: errorText(error) });
			if (kind === "exhausted") setRemaining(0);
			if (kind) await onChanged();
		},
	});
	// Finished only once nothing is left to play and the last agreement is settled: a failed confirmation of the
	// last step keeps Next available to settle it.
	const scriptDone = scriptFinished({
		remaining,
		stopped: stopped?.kind ?? null,
		transcript: conversation.transcript,
		character: conversation.character,
	});

	const hangUp = useMutation({
		mutationFn: () => closeConversation(conversation.id),
		onSuccess: async (call) => {
			onClosed(call);
			onOffer?.(null);
			await onChanged();
		},
		onError: () => onChanged(),
	});

	// A call that can't go on (its script can't take over after live lines): end it and ring the same
	// Character again for a fresh scripted call, if the world allows.
	const redial = useMutation({
		mutationFn: async () => {
			onClosed(await closeConversation(conversation.id));
			return openConversation(timelineId, conversation.character);
		},
		onSuccess: (call) => onFocusCall(call.id),
		onSettled: () => onChanged(),
	});

	const end = useRef<HTMLLIElement>(null);
	const lines = conversation.transcript.length;
	// biome-ignore lint/correctness/useExhaustiveDependencies: scroll whenever a line is added or sent.
	useEffect(() => {
		end.current?.scrollIntoView({ block: "end" });
	}, [lines, say.isPending, next.isPending]);

	const send = (said: string) => {
		const line = said.trim();
		if (!line || say.isPending || hangUp.isPending || !stillTakesInput())
			return;
		voice.cancelRecording();
		say.mutate(line);
	};

	const retry = async () => {
		if (!unsent) return;
		// Re-read capabilities first: if the model is still away the card stays on the script, line kept. A switch
		// begun meanwhile leaves it unsent too.
		await retryUnsent(unsent.line, {
			recheck: async () =>
				(await capabilities.refetch()).data?.character_llm !== false,
			takesInput: stillTakesInput,
			send,
		});
	};

	const busy =
		leaving ||
		say.isPending ||
		next.isPending ||
		hangUp.isPending ||
		redial.isPending;
	// A scripted agreement offered but never carried out (the call went on hold before it was confirmed): Next
	// offers it again before the script goes on.
	const unsettled = unsettledAgreement(
		conversation.transcript,
		conversation.character,
	);

	return (
		<section
			ref={section}
			tabIndex={-1}
			aria-label={`Call with ${name}`}
			className="flex min-w-0 flex-col rounded border bg-white focus-visible:outline-2 focus-visible:outline-gray-900"
		>
			<header className="flex items-center gap-3 border-b px-4 py-3">
				<h2 className="wrap-anywhere min-w-0 font-semibold">
					{closed ? `Call with ${name} ended` : `On a call with ${name}`}
				</h2>
				{closed ? (
					<button
						type="button"
						onClick={() => onDismiss(conversation.id)}
						className="ml-auto rounded border px-3 py-1 hover:bg-gray-100"
					>
						Done
					</button>
				) : (
					<button
						type="button"
						disabled={leaving || hangUp.isPending || redial.isPending}
						onClick={() => {
							voice.cancelRecording();
							hangUp.mutate();
						}}
						className="ml-auto rounded border px-3 py-1 hover:bg-gray-100 disabled:opacity-50"
					>
						Hang up
					</button>
				)}
			</header>
			<ol
				// A log: each new line is announced as it arrives.
				role="log"
				aria-label="Conversation"
				className="max-h-96 min-h-32 space-y-3 overflow-y-auto p-4"
			>
				{lines === 0 && !busy && !closed && (
					<li className="text-gray-500">
						{scripted
							? `Press Next to hear ${name}.`
							: `Say something to ${name}.`}
					</li>
				)}
				{conversation.transcript.map((line, i) =>
					line.speaker === SYSTEM ? (
						<li
							// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
							key={i}
							className="wrap-anywhere text-center text-xs italic text-gray-500"
						>
							{line.text}
						</li>
					) : (
						<Line
							// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
							key={i}
							speaker={line.speaker === PARTICIPANT ? "You" : name}
							text={line.text}
							mine={line.speaker === PARTICIPANT}
							notCarriedOut={
								i === notCarriedOut || notAgreed(line, next.isPending)
							}
							refusal={line.refusal}
						/>
					),
				)}
				{say.isPending && !closed && (
					<>
						<Line speaker="You" text={say.variables} mine />
						<li className="text-gray-500">{name} is replying…</li>
					</>
				)}
				{notice && !closed && (
					<li>
						<output className="wrap-anywhere block text-amber-800">
							{notice}
						</output>
					</li>
				)}
				<li ref={end} />
			</ol>
			{!leaving && (
				<ConversationReplyAudio
					voice={voice}
					thinking={!closed && say.isPending}
				/>
			)}
			{closed && (
				<div className="border-t p-4">
					{conversation.recap ? (
						<section aria-label="Call recap">
							<p className="text-xs font-semibold uppercase tracking-wide text-gray-600">
								Recap
							</p>
							<p className="wrap-anywhere mt-1 whitespace-pre-line">
								{conversation.recap}
							</p>
						</section>
					) : conversation.close_reason !== null ? (
						<p className="text-gray-600">The call has ended.</p>
					) : (
						<p className="text-gray-600">Writing up the call…</p>
					)}
				</div>
			)}
			{!closed && unsent && (
				<div className="flex flex-col gap-2 border-t p-4">
					<p className="wrap-anywhere text-amber-800">{unsent.message}</p>
					{unsent.line !== text.trim() && (
						<p className="wrap-anywhere rounded bg-gray-100 px-3 py-2 text-gray-700">
							Your line: “{unsent.line}”
						</p>
					)}
					<div className="flex flex-wrap items-center gap-2">
						{scripted ? (
							<p className="text-gray-600">
								Your line is kept until the live model is back.
							</p>
						) : (
							<button
								type="button"
								disabled={busy || capabilities.isFetching}
								onClick={() => void retry()}
								className="rounded bg-gray-900 px-3 py-1.5 text-white hover:bg-gray-700 disabled:opacity-50"
							>
								{capabilities.isFetching ? "Checking…" : "Send again"}
							</button>
						)}
						<button
							type="button"
							onClick={() => setUnsent(null)}
							className="rounded border px-3 py-1.5 hover:bg-gray-100"
						>
							Drop it
						</button>
					</div>
				</div>
			)}
			{!closed && scripted && (
				<div className="flex flex-col gap-2 border-t p-4">
					<p className="text-gray-600">
						{outage
							? `${name}'s live model is unavailable, so this call goes on from a script if it can.`
							: "No live model is available, so this call is played from a script."}
					</p>
					{voice.note && <output className="block">{voice.note}</output>}
					{unsettled && !next.isPending && !scriptDone && (
						<p className="text-gray-600">
							What {name} last agreed hasn't been settled yet (the call may have
							gone on hold first). Press Next to settle it.
						</p>
					)}
					{scriptDone && (
						<p className="text-gray-600">
							That's everything {name} had to say. Hang up when you're ready.
						</p>
					)}
					{stopped && stopped.kind !== "exhausted" && (
						<div className="flex flex-col gap-2">
							<p className="wrap-anywhere text-gray-700">
								{stoppedText(stopped.kind, stopped.detail, name)}
							</p>
							{stopped.kind === "diverged" && (
								<button
									type="button"
									disabled={busy}
									onClick={() => redial.mutate()}
									className="self-start rounded border px-3 py-1.5 hover:bg-gray-100 disabled:opacity-50"
								>
									{redial.isPending
										? "Calling…"
										: `Hang up and call ${name} again`}
								</button>
							)}
						</div>
					)}
					{redial.isError && (
						<p className="wrap-anywhere text-red-700">
							Couldn't call again: {errorText(redial.error)}
						</p>
					)}
					{hangUp.isError && (
						<p className="text-red-700">
							Couldn't hang up: {errorText(hangUp.error)}
						</p>
					)}
					<button
						type="button"
						disabled={busy || scriptDone}
						onClick={() => next.mutate()}
						className="self-start rounded bg-gray-900 px-4 py-2 text-white hover:bg-gray-700 disabled:opacity-50"
					>
						{next.isPending ? "Playing…" : "Next"}
					</button>
				</div>
			)}
			{!closed && !scripted && (
				<form
					className="flex flex-col gap-3 border-t p-4"
					onSubmit={(e) => {
						e.preventDefault();
						send(text);
					}}
				>
					{hangUp.isError && (
						<p className="text-red-700">
							Couldn't hang up: {errorText(hangUp.error)}
						</p>
					)}
					{/* During a switch away the outgoing card takes nothing: no microphone, no typing, no sending. */}
					<fieldset disabled={!input} className="contents">
						<ConversationVoiceControls
							voice={voice}
							busy={say.isPending || hangUp.isPending || !input}
							onTranscript={send}
						/>
						<div className="flex flex-col gap-2">
							<label
								htmlFor={`say-${conversation.id}`}
								className="text-gray-600"
							>
								Or type
							</label>
							<textarea
								id={`say-${conversation.id}`}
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
						</div>
					</fieldset>
				</form>
			)}
		</section>
	);
}

/** What a stopped scripted exchange means for the trainee. */
function stoppedText(
	kind: ScriptedStop | "other",
	detail: string,
	name: string,
): string {
	switch (kind) {
		case "diverged":
			return `This call already went live, so ${name}'s script can't pick it up. You can hang up, or hang up and ring ${name} for a fresh scripted call.`;
		case "stale":
			return "Something else was said on this call just now. Press Next to carry on.";
		case "closed":
			return "This call is no longer open.";
		default:
			return detail;
	}
}

function Line({
	speaker,
	text,
	mine,
	notCarriedOut,
	refusal,
}: {
	speaker: string;
	text: string;
	mine: boolean;
	notCarriedOut?: boolean;
	refusal?: string;
}) {
	return (
		<li className={mine ? "text-right" : ""}>
			<p className="text-xs uppercase tracking-wide text-gray-500">{speaker}</p>
			<p
				className={`wrap-anywhere inline-block max-w-full rounded px-3 py-2 text-left ${mine ? "bg-gray-900 text-white" : "bg-gray-100"} ${notCarriedOut ? "text-gray-500 line-through decoration-gray-400" : ""}`}
			>
				{text}
			</p>
			{notCarriedOut && (
				<p className="text-xs text-amber-800">{notAgreedText(refusal)}</p>
			)}
		</li>
	);
}

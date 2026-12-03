// The current conversation on the play screen. A ringing call (Answer or Decline), an open call (speak,
// or type; scripted mode when no Character model is available) and, once it ends, the call's recap.
// An agreement is never a card here: in live play the server commits it from the trainee's words, and in
// scripted mode it is confirmed for them (a proposal: the script is fixed, so there is nothing to weigh).

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import {
	ConversationReplyAudio,
	ConversationVoiceControls,
	useConversationVoice,
} from "#/components/ConversationVoice";
import {
	ApiError,
	answerConversation,
	type Conversation,
	closeConversation,
	declineConversation,
	fetchCapabilities,
	MAX_LINE_CHARS,
	PARTICIPANT,
	playScriptedNext,
	SYSTEM,
	sayToCharacter,
	submitAction,
} from "#/lib/api";

function errorText(error: unknown): string {
	if (error instanceof ApiError && error.detail) return error.detail;
	return error instanceof Error ? error.message : "Something went wrong.";
}

/** What the stage needs from the play screen. */
export interface StageProps {
	timelineId: string;
	/** The Timeline's open or ringing call, as the server last said (undefined while loading). */
	ringing: Conversation | null;
	/** The call shown in the card: open, or closed with its recap until dismissed. */
	card: Conversation | null;
	nameOf: (uid: string) => string;
	/** Re-read everything the light view shows. Resolves once it has. */
	onChanged: () => Promise<unknown>;
	/** A Turn was committed: `sentence` is its line for the decisions list. */
	onDecision: (actionId: string, sentence: string) => void;
	/** The call was hung up: show it closed, with its recap. */
	onHungUp: (closed: Conversation) => void;
	onDismiss: () => void;
	ended: boolean;
}

export function CallStage(props: StageProps) {
	const { ringing, card, ended } = props;
	return (
		<div className="flex flex-col gap-4">
			{ringing?.status === "ringing" && (
				<IncomingCall
					key={ringing.id}
					conversation={ringing}
					name={props.nameOf(ringing.character)}
					onChanged={props.onChanged}
				/>
			)}
			{card ? (
				<CallCard
					key={card.id}
					{...props}
					conversation={card}
					name={props.nameOf(card.character)}
				/>
			) : (
				ringing?.status !== "ringing" &&
				!ended && (
					<section
						aria-label="No call"
						className="rounded border border-dashed bg-white p-6 text-center text-gray-600"
					>
						No one is on the line. Call someone from the list.
					</section>
				)
			)}
		</div>
	);
}

function IncomingCall({
	conversation,
	name,
	onChanged,
}: {
	conversation: Conversation;
	name: string;
	onChanged: () => Promise<unknown>;
}) {
	const pickUp = useMutation({
		mutationFn: (answer: boolean) =>
			answer
				? answerConversation(conversation.id)
				: declineConversation(conversation.id),
		// Stay pending until the screen has re-read: a decline may bring the next waiting call at once.
		onSuccess: () => onChanged(),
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
			<h2 className="mt-1 text-xl font-semibold">{name} is calling</h2>
			{conversation.opening_reason && (
				<p className="mt-1 text-gray-700">{conversation.opening_reason}</p>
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

function CallCard({
	timelineId,
	conversation,
	name,
	onChanged,
	onDecision,
	onHungUp,
	onDismiss,
}: StageProps & { conversation: Conversation; name: string }) {
	const closed = conversation.status === "closed";
	const [text, setText] = useState("");
	// The engine's refusal of something just agreed, for a scripted agreement (a spoken one is in the Transcript).
	const [notice, setNotice] = useState("");
	// The microphone closes with the call; the last reply stays playable.
	const voice = useConversationVoice(conversation.id, !closed);
	const queryClient = useQueryClient();

	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilities(signal),
		staleTime: 30_000,
	});
	const scripted = capabilities.data?.character_llm === false;

	const say = useMutation({
		mutationFn: (line: string) =>
			sayToCharacter(conversation.id, line, "implicit"),
		onMutate: () => setNotice(""),
		onSuccess: async (result, line) => {
			// Keep a draft typed while the reply was pending.
			setText((draft) => (draft.trim() === line ? "" : draft));
			void voice.playReply(result.reply);
			const commitment = result.commitment;
			if (commitment?.result?.status === "accepted" && commitment.sentence)
				onDecision(commitment.result.action_id, commitment.sentence);
			await onChanged();
		},
		onError: async (error, line) => {
			if (error instanceof ApiError && error.status === 503) {
				// The Character model went away since capabilities were read: read them again, so the card
				// falls back to scripted mode if it is.
				await queryClient.invalidateQueries({ queryKey: ["capabilities"] });
				return;
			}
			if (error instanceof ApiError && [409, 429].includes(error.status)) {
				// The line wasn't saved: give it back to say again.
				setText((draft) => (draft.trim() ? draft : line));
				if (error.status === 409) await onChanged();
			}
		},
	});

	// Scripted mode: the next scripted exchange, and its agreement (if any) confirmed through the same
	// validated submit a Proposal card would use.
	const [remaining, setRemaining] = useState<number | null>(null);
	const next = useMutation({
		mutationFn: async () => {
			const step = await playScriptedNext(conversation.id);
			const offer = step.proposal;
			if (!offer) return { step, result: null, failure: null };
			try {
				const result = await submitAction(
					timelineId,
					{ type: offer.type, params: offer.params },
					null,
					offer.actor,
					conversation.id,
					offer.offer_id,
				);
				return { step, result, failure: null };
			} catch (error) {
				return { step, result: null, failure: errorText(error) };
			}
		},
		onMutate: () => setNotice(""),
		onSuccess: async ({ step, result, failure }) => {
			setRemaining(step.remaining);
			void voice.playReply(step.reply);
			if (result?.status === "accepted" && step.proposal)
				onDecision(result.action_id, `Agreed: ${step.proposal.paraphrase}`);
			else if (result?.status === "rejected")
				setNotice(`Not possible: ${result.reasons.join("; ")}.`);
			else if (failure) setNotice(failure);
			await onChanged();
		},
		// A 409: the call closed or moved on, or the script is done. The error's own words are shown.
		onError: async (error) => {
			if (error instanceof ApiError && error.status === 409) {
				setRemaining(0);
				await onChanged();
			}
		},
	});
	const scriptDone = remaining === 0;

	const hangUp = useMutation({
		mutationFn: () => closeConversation(conversation.id),
		onSuccess: async (call) => {
			onHungUp(call);
			await onChanged();
		},
		onError: () => onChanged(),
	});

	const end = useRef<HTMLLIElement>(null);
	const lines = conversation.transcript.length;
	// biome-ignore lint/correctness/useExhaustiveDependencies: scroll whenever a line is added or sent.
	useEffect(() => {
		end.current?.scrollIntoView({ block: "end" });
	}, [lines, say.isPending, next.isPending]);

	const send = (input: string) => {
		const line = input.trim();
		if (!line || say.isPending || hangUp.isPending) return;
		voice.cancelRecording();
		say.mutate(line);
	};

	const busy = say.isPending || next.isPending || hangUp.isPending;
	const unavailable = say.error instanceof ApiError && say.error.status === 503;

	return (
		<section
			aria-label={`Call with ${name}`}
			className="flex flex-col rounded border bg-white"
		>
			<header className="flex items-center gap-3 border-b px-4 py-3">
				<h2 className="font-semibold">
					{closed ? `Call with ${name} ended` : `On a call with ${name}`}
				</h2>
				{closed ? (
					<button
						type="button"
						onClick={onDismiss}
						className="ml-auto rounded border px-3 py-1 hover:bg-gray-100"
					>
						Done
					</button>
				) : (
					<button
						type="button"
						disabled={hangUp.isPending}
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
						// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
						<li key={i} className="text-center text-xs italic text-gray-500">
							{line.text}
						</li>
					) : (
						<Line
							// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
							key={i}
							speaker={line.speaker === PARTICIPANT ? "You" : name}
							text={line.text}
							mine={line.speaker === PARTICIPANT}
						/>
					),
				)}
				{say.isPending && !closed && (
					<>
						<Line speaker="You" text={say.variables} mine />
						<li className="text-gray-500">{name} is replying…</li>
					</>
				)}
				<li ref={end} />
			</ol>
			<ConversationReplyAudio voice={voice} />
			{notice && (
				<output className="block px-4 pb-3 text-amber-800">{notice}</output>
			)}
			{closed && (
				<div className="border-t p-4">
					{conversation.recap ? (
						<section aria-label="Call recap">
							<p className="text-xs font-semibold uppercase tracking-wide text-gray-600">
								Recap
							</p>
							<p className="mt-1 whitespace-pre-line">{conversation.recap}</p>
						</section>
					) : conversation.close_reason !== null ? (
						<p className="text-gray-600">The call has ended.</p>
					) : (
						<p className="text-gray-600">Writing up the call…</p>
					)}
				</div>
			)}
			{!closed && scripted && (
				<div className="flex flex-col gap-2 border-t p-4">
					<p className="text-gray-600">
						No live model is available, so this call is played from a script.
					</p>
					{scriptDone && (
						<p className="text-gray-600">
							That's everything {name} had to say. Hang up when you're ready.
						</p>
					)}
					{next.isError && (
						<p className="text-red-700">{errorText(next.error)}</p>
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
					{unavailable && (
						<p className="text-gray-700">{errorText(say.error)}</p>
					)}
					{say.error instanceof ApiError && say.error.status === 409 && (
						<p className="text-gray-700">
							The call moved on while you were speaking, so your line wasn't
							sent. It's back in the box.
						</p>
					)}
					{say.error instanceof ApiError && say.error.status === 429 && (
						<p className="text-amber-800">
							{errorText(say.error)} Your line is back in the box.
						</p>
					)}
					{say.isError &&
						!(
							say.error instanceof ApiError &&
							[409, 429, 503].includes(say.error.status)
						) && <p className="text-red-700">{errorText(say.error)}</p>}
					{hangUp.isError && (
						<p className="text-red-700">
							Couldn't hang up: {errorText(hangUp.error)}
						</p>
					)}
					<ConversationVoiceControls
						voice={voice}
						busy={say.isPending || hangUp.isPending}
						onTranscript={send}
					/>
					<div className="flex flex-col gap-2">
						<label htmlFor={`say-${conversation.id}`} className="text-gray-600">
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
				</form>
			)}
		</section>
	);
}

function Line({
	speaker,
	text,
	mine,
}: {
	speaker: string;
	text: string;
	mine: boolean;
}) {
	return (
		<li className={mine ? "text-right" : ""}>
			<p className="text-xs uppercase tracking-wide text-gray-500">{speaker}</p>
			<p
				className={`inline-block rounded px-3 py-2 text-left ${mine ? "bg-gray-900 text-white" : "bg-gray-100"}`}
			>
				{text}
			</p>
		</li>
	);
}

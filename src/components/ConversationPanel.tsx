// Conversations with the Scenario's Characters. Talking takes no Turn and changes nothing in the world.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import {
	ConversationVoiceControls,
	useConversationVoice,
} from "#/components/ConversationVoice";
import {
	ApiError,
	answerConversation,
	type CharacterSummary,
	type Conversation,
	closeConversation,
	declineConversation,
	fetchCharacters,
	fetchCurrentConversation,
	MAX_LINE_CHARS,
	openConversation,
	PARTICIPANT,
	sayToCharacter,
} from "#/lib/api";

export const conversationKey = (timelineId: string) => [
	"conversation",
	timelineId,
];

export function useCharacters() {
	return useQuery({
		queryKey: ["characters"],
		queryFn: fetchCharacters,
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
	ended,
}: {
	timelineId: string;
	ended: boolean;
}) {
	const characters = useCharacters();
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

/** The ringing or open call, docked beside the graph: Answer and Decline while it rings, then the
 * Transcript, a typed line, and hang up. Renders nothing between calls. */
export function ConversationPanel({ timelineId }: { timelineId: string }) {
	const current = useCurrentConversation(timelineId);
	const characters = useCharacters();
	const conversation = current.data;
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
			key={conversation.id}
			timelineId={timelineId}
			conversation={conversation}
			character={character}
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
		onSuccess: (updated) =>
			// Answered: the panel becomes the open call. Declined: it closes and the panel goes away.
			queryClient.setQueryData(
				conversationKey(timelineId),
				updated.status === "closed" ? null : updated,
			),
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
	conversation,
	character,
}: {
	timelineId: string;
	conversation: Conversation;
	character: CharacterSummary | undefined;
}) {
	const name = character?.name ?? conversation.character;
	const [text, setText] = useState("");
	const voice = useConversationVoice(conversation.id);
	const queryClient = useQueryClient();
	const refetch = () =>
		queryClient.invalidateQueries({ queryKey: conversationKey(timelineId) });
	const say = useMutation({
		mutationFn: (line: string) => sayToCharacter(conversation.id, line),
		onSuccess: async ({ reply }, line) => {
			setText((draft) => (draft.trim() === line ? "" : draft));
			void voice.playReply(reply);
			await refetch();
		},
		// A 409 means the call closed elsewhere.
		onError: (error) => {
			if (error instanceof ApiError && error.status === 409) refetch();
		},
	});
	const hangUp = useMutation({
		mutationFn: () => closeConversation(conversation.id),
		onSettled: refetch,
	});
	const unavailable = say.error instanceof ApiError && say.error.status === 503;
	const end = useRef<HTMLLIElement>(null);
	const lines = conversation.transcript.length;
	// biome-ignore lint/correctness/useExhaustiveDependencies: scroll whenever a line is added or sent.
	useEffect(() => {
		end.current?.scrollIntoView({ block: "end" });
	}, [lines, say.isPending]);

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
				<span className="inline-block h-2 w-2 rounded-full bg-green-600" />
				<span className="font-semibold">On a call with {name}</span>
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
			</div>
			<ol className="flex-1 space-y-3 overflow-y-auto p-4">
				{lines === 0 && !say.isPending && (
					<li className="text-gray-500">
						Say something to {name}. Talking takes no game time.
					</li>
				)}
				{conversation.transcript.map((line, i) => (
					<TranscriptEntry
						// The Transcript only grows, so a line's position is stable.
						// biome-ignore lint/suspicious/noArrayIndexKey: append-only list
						key={i}
						speaker={line.speaker === PARTICIPANT ? "You" : name}
						text={line.text}
						mine={line.speaker === PARTICIPANT}
					/>
				))}
				{say.isPending && (
					<>
						<TranscriptEntry speaker="You" text={say.variables} mine />
						<li className="text-gray-500">{name} is replying…</li>
					</>
				)}
				<li ref={end} />
			</ol>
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
				{say.isError && !unavailable && (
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
		</aside>
	);
}

function TranscriptEntry({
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

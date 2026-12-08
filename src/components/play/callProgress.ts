// What a call card may do right now, from the call as the server last said and the switch under way. No React here.

import type { ScriptedStop, TranscriptLine } from "#/lib/api";
import type { ReplyQueue } from "#/lib/replyQueue";

/**
 * Whether the call's last scripted agreement is still unsettled: its offering line is the Transcript's last, still
 * "offered" (no confirmation carried it out or refused it). Next offers it again before the script goes on.
 */
export function unsettledAgreement(
	transcript: Pick<TranscriptLine, "speaker" | "agreement">[],
	character: string,
): boolean {
	const last = transcript.at(-1);
	return last?.speaker === character && last.agreement === "offered";
}

/**
 * Whether the scripted call is finished: the server said the script is played in full, or nothing is left to play
 * and nothing is left to settle. A last agreement whose confirmation failed keeps Next available to settle it.
 */
export function scriptFinished(state: {
	remaining: number | null;
	stopped: ScriptedStop | "other" | null;
	transcript: Pick<TranscriptLine, "speaker" | "agreement">[];
	character: string;
}): boolean {
	if (state.stopped === "exhausted") return true;
	return (
		state.remaining === 0 &&
		!unsettledAgreement(state.transcript, state.character)
	);
}

/**
 * Whether the card takes the trainee's input (typing, sending, the microphone): only while its call is open and not
 * being switched away from. During a switch the outgoing card is still on screen until the refresh lands.
 */
export function takesInput(state: {
	closed: boolean;
	leaving: boolean;
}): boolean {
	return !state.closed && !state.leaving;
}

/**
 * Retry an unsent line: re-check the model first, then send only if the card still takes input at that moment (a
 * switch may have begun while the check was awaited). Returns whether it was sent.
 */
export async function retryUnsent(
	line: string,
	deps: {
		recheck: () => Promise<boolean>;
		takesInput: () => boolean;
		send: (line: string) => void;
	},
): Promise<boolean> {
	if (!(await deps.recheck())) return false;
	if (!deps.takesInput()) return false;
	deps.send(line);
	return true;
}

/**
 * Whether the card takes input right now, for code that runs after an await: as of its latest render, and not being
 * left. A switch marks the outgoing call away in the reply queue synchronously when it starts, before React renders
 * the handoff, so a retry resuming in between sees it.
 */
export function inputGate(
	rendered: { readonly current: boolean },
	queue: Pick<ReplyQueue, "isAway">,
	conversationId: string,
): () => boolean {
	return () => rendered.current && !queue.isAway(conversationId);
}

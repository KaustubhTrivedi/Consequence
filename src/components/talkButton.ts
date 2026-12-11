// The talk button of a voice call: tap once to start speaking, tap again to send. No holding, so it is as easy on a
// phone as with a mouse or keyboard.

export type TalkPhase = "off" | "enabling" | "ready" | "talking" | "sending";

export interface TalkButton {
	label: string;
	/** What a tap does now: start a take, send it, or nothing (the button shows as disabled). */
	action: "start" | "send" | null;
}

export function talkButton({
	phase,
	speaking,
	busy,
}: {
	phase: TalkPhase;
	/** The Character's reply is playing: starting a take cuts it off. */
	speaking: boolean;
	/** The last line is still being answered. */
	busy: boolean;
}): TalkButton {
	if (phase === "talking") return { label: "Tap to send", action: "send" };
	if (phase === "sending") return { label: "Sending…", action: null };
	const label = speaking ? "Tap to interrupt" : "Tap to talk";
	return { label, action: phase === "ready" && !busy ? "start" : null };
}

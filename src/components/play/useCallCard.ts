import { useEffect, useRef, useState } from "react";
import { type Conversation, fetchConversation } from "#/lib/api";

/**
 * The call the play screen shows in its card: the open call, and once it closes (hung up, the Character
 * ended it, the exchange cap, or the Timeline ended) the same call shown closed with its recap until it is
 * dismissed. Keeping one card across the close lets the last reply, often a goodbye, finish playing.
 *
 * `current` is the Timeline's open or ringing call as the server last said (undefined while loading).
 * A ringing call is never the card: it has its own Answer/Decline.
 */
export function useCallCard(current: Conversation | null | undefined) {
	const [card, setCard] = useState<Conversation | null>(null);
	const dismissed = useRef<string | null>(null);

	useEffect(() => {
		if (current === undefined) return;
		if (current?.status === "open") {
			if (current.id !== dismissed.current) setCard(current);
			return;
		}
		// The call is no longer open here: show it closed at once; the recap is fetched below.
		setCard((prev) =>
			prev?.status === "open" ? { ...prev, status: "closed" } : prev,
		);
	}, [current]);

	// A call shown closed without its recap (it vanished from the server's current call, or the Character
	// ended it) is read once to get its recap and final lines.
	const needsRecap = card?.status === "closed" && card.recap === null;
	const id = card?.id;
	useEffect(() => {
		if (!needsRecap || !id) return;
		let cancelled = false;
		fetchConversation(id)
			.then((call) => {
				if (cancelled) return;
				if (call.status === "closed")
					setCard((prev) => (prev?.id === id ? call : prev));
			})
			.catch(() => {
				// The card stays closed without a recap; the trainee can carry on.
			});
		return () => {
			cancelled = true;
		};
	}, [needsRecap, id]);

	function dismiss() {
		dismissed.current = card?.id ?? null;
		setCard(null);
	}
	return { card, setCard, dismiss };
}

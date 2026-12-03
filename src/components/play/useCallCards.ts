import { useEffect, useRef, useState } from "react";
import { type Conversation, fetchConversation } from "#/lib/api";

/**
 * The calls the play screen shows as cards, newest first: at most one open, then the ones that have closed
 * (hung up, ended by the Character, the exchange cap, or the Timeline ending) until each is dismissed.
 * A closed call keeps its own card, so its last reply (often a goodbye) finishes playing and its recap stays
 * up while a new call rings or is answered. A card keeps its place when its call closes, so nothing remounts.
 *
 * `current` is the Timeline's open or ringing call as the server last said (undefined while loading). A
 * ringing call is never a card: it has its own Answer/Decline. A call closed here (`close`) stays closed
 * whatever a refresh still in flight says about it.
 */
export function useCallCards(current: Conversation | null | undefined) {
	const [cards, setCards] = useState<Conversation[]>([]);
	const closedHere = useRef(new Set<string>());

	useEffect(() => {
		if (current === undefined) return;
		const open =
			current?.status === "open" && !closedHere.current.has(current.id)
				? current
				: null;
		setCards((prev) => {
			// A card the server no longer has open is shown closed at once; its recap is fetched below.
			const next = prev.map((card) =>
				card.status === "open" && card.id !== open?.id
					? { ...card, status: "closed" as const }
					: card,
			);
			if (!open) return next;
			return next.some((card) => card.id === open.id)
				? next.map((card) => (card.id === open.id ? open : card))
				: [open, ...next];
		});
	}, [current]);

	// A call shown closed without its recap (it vanished from the server's current call, or it closed in a
	// reply whose last lines aren't here yet) is read once, for its recap and final lines.
	const pending = cards
		.filter((card) => card.status === "closed" && card.recap === null)
		.map((card) => card.id)
		.join(",");
	useEffect(() => {
		if (!pending) return;
		let cancelled = false;
		for (const id of pending.split(",")) {
			fetchConversation(id)
				.then((call) => {
					if (cancelled || call.status !== "closed") return;
					setCards((prev) => prev.map((c) => (c.id === id ? call : c)));
				})
				.catch(() => {
					if (cancelled) return;
					// No recap to wait for: the card says the call ended.
					setCards((prev) =>
						prev.map((c) =>
							c.id === id && c.close_reason === null
								? { ...c, close_reason: "ended" }
								: c,
						),
					);
				});
		}
		return () => {
			cancelled = true;
		};
	}, [pending]);

	/** This call is over (the response said so): show it closed now, whatever the next refresh brings. */
	function close(call: Conversation) {
		closedHere.current.add(call.id);
		setCards((prev) =>
			prev.some((c) => c.id === call.id)
				? prev.map((c) => (c.id === call.id ? call : c))
				: [call, ...prev],
		);
	}

	function dismiss(id: string) {
		closedHere.current.add(id);
		setCards((prev) => prev.filter((c) => c.id !== id));
	}
	return { cards, close, dismiss };
}

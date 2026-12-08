/**
 * Keep replies in call order. An interrupt invalidates scheduled and active replies together.
 *
 * Each reply may name the call it belongs to (`owner`). Switching away from a call (`leave`) interrupts what is
 * playing and refuses that call's replies, replays and microphone captures until it is the active call again
 * (`activate`), so nothing of a call being put on hold can start over the next one during the handoff.
 */
export class ReplyQueue {
	private tail?: Promise<void>;
	private turn = new AbortController();
	private away = new Set<string>();

	get signal() {
		return this.turn.signal;
	}

	async enqueue(
		play: () => Promise<void>,
		signal = this.signal,
		owner?: string,
	) {
		if (signal.aborted || this.isAway(owner)) return;
		const previous = this.tail;
		let finish!: () => void;
		const pending = new Promise<void>((resolve) => {
			finish = resolve;
		});
		this.tail = pending;
		try {
			// Start an idle queue in the click handler so replay keeps the browser's user activation.
			if (previous) await previous;
			if (!signal.aborted && !this.isAway(owner)) await play();
		} finally {
			if (this.tail === pending) this.tail = undefined;
			finish();
		}
	}

	interrupt() {
		this.turn.abort();
		this.turn = new AbortController();
		this.tail = undefined;
	}

	/** The trainee is switching away from `owner`'s call: stop what plays, and refuse that call until it is active. */
	leave(owner: string) {
		this.away.add(owner);
		this.interrupt();
	}

	/** `owner`'s call is the active call again (resumed, or the switch away failed). */
	activate(owner: string) {
		this.away.delete(owner);
	}

	/** Whether `owner`'s call is being left: its replies, replays and captures must not start. */
	isAway(owner?: string) {
		return owner !== undefined && this.away.has(owner);
	}
}

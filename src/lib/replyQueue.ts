/** Keep replies in call order. An interrupt invalidates scheduled and active replies together. */
export class ReplyQueue {
	private tail?: Promise<void>;
	private turn = new AbortController();

	get signal() {
		return this.turn.signal;
	}

	async enqueue(play: () => Promise<void>, signal = this.signal) {
		if (signal.aborted) return;
		const previous = this.tail;
		let finish!: () => void;
		const pending = new Promise<void>((resolve) => {
			finish = resolve;
		});
		this.tail = pending;
		try {
			// Start an idle queue in the click handler so replay keeps the browser's user activation.
			if (previous) await previous;
			if (!signal.aborted) await play();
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
}

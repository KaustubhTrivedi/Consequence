/** Keep replies in call order. An interrupt invalidates scheduled and active replies together. */
export class ReplyQueue {
	private tail = Promise.resolve();
	private turn = new AbortController();

	get signal() {
		return this.turn.signal;
	}

	enqueue(play: () => Promise<void>, signal = this.signal) {
		const reply = this.tail.then(() => {
			if (!signal.aborted) return play();
		});
		this.tail = reply.catch(() => {});
		return reply;
	}

	interrupt() {
		this.turn.abort();
		this.turn = new AbortController();
		this.tail = Promise.resolve();
	}
}

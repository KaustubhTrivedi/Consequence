// Collect 100 ms of mono little-endian PCM16 at a time for Scribe.
class SpeechProcessor extends AudioWorkletProcessor {
	constructor() {
		super();
		this.take = null;
		this.reset();
		this.port.onmessage = ({ data }) => {
			if (data.type === "start") {
				this.reset();
				this.take = data.take;
			} else if (this.take !== null) {
				// The final chunk is zero-padded if released between chunks.
				if (data.type === "commit") this.send(true);
				this.take = null;
			}
		};
	}

	reset() {
		this.buffer = new ArrayBuffer((sampleRate / 10) * 2);
		this.samples = new DataView(this.buffer);
		this.offset = 0;
	}

	send(commit) {
		this.port.postMessage(
			{ audio: this.buffer, commit, take: this.take },
			[this.buffer],
		);
		this.reset();
	}

	process(inputs) {
		const channel = inputs[0]?.[0];
		if (this.take === null || !channel) return true;
		for (const sample of channel) {
			const clamped = Math.max(-1, Math.min(1, sample));
			this.samples.setInt16(
				this.offset,
				clamped * (clamped < 0 ? 32768 : 32767),
				true,
			);
			this.offset += 2;
			if (this.offset === this.buffer.byteLength) this.send(false);
		}
		return true;
	}
}

registerProcessor("speech", SpeechProcessor);

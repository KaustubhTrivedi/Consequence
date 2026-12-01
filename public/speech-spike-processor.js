// Collect 100 ms of little-endian PCM16 at a time for the Scribe WebSocket.
class SpeechSpikeProcessor extends AudioWorkletProcessor {
	constructor() {
		super();
		this.recording = false;
		this.reset();
		this.port.onmessage = ({ data }) => {
			if (data === "start") {
				this.reset();
				this.recording = true;
			} else if (data === "stop" && this.recording) {
				this.recording = false;
				// Final chunk is zero-padded if the button was released between chunks.
				this.send(true);
			}
		};
	}

	reset() {
		this.buffer = new ArrayBuffer((sampleRate / 10) * 2);
		this.samples = new DataView(this.buffer);
		this.offset = 0;
	}

	send(commit) {
		this.port.postMessage({ audio: this.buffer, commit }, [this.buffer]);
		this.reset();
	}

	process(inputs) {
		const channel = inputs[0]?.[0];
		if (!this.recording || !channel) return true;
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

registerProcessor("speech-spike", SpeechSpikeProcessor);

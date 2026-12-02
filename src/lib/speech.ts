import { ApiError, mintSpeechToken } from "#/lib/api";

const sampleRate = 16_000;

type AudioChunk = { audio: ArrayBuffer; commit: boolean };

export async function openMicrophone(
	signal: AbortSignal,
	onChunk: (chunk: AudioChunk) => void,
) {
	if (!navigator.mediaDevices?.getUserMedia)
		throw new Error("Microphone access requires HTTPS or localhost.");

	const context = new AudioContext({ sampleRate });
	let stream: MediaStream | undefined;
	let take = 0;
	let activeTake: number | undefined;
	function close() {
		for (const track of stream?.getTracks() ?? []) track.stop();
		void context.close();
	}
	try {
		if (!context.audioWorklet || context.sampleRate !== sampleRate)
			throw new Error("This browser cannot capture 16 kHz microphone audio.");
		await context.resume();
		signal.throwIfAborted();
		stream = await navigator.mediaDevices.getUserMedia({ audio: true });
		signal.throwIfAborted();
		const track = stream.getAudioTracks()[0];
		track.enabled = false;
		await context.audioWorklet.addModule("/speech-processor.js");
		signal.throwIfAborted();
		const processor = new AudioWorkletNode(context, "speech", {
			channelCount: 1,
			channelCountMode: "explicit",
		});
		processor.port.onmessage = ({
			data,
		}: MessageEvent<AudioChunk & { take: number }>) => {
			// A cancelled take's queued audio can arrive after the next take starts.
			if (data.take === activeTake) onChunk(data);
		};
		// The processor leaves its output silent.
		context.createMediaStreamSource(stream).connect(processor);
		processor.connect(context.destination);
		return {
			start() {
				activeTake = ++take;
				processor.port.postMessage({ type: "start", take });
				track.enabled = true;
			},
			stop(commit: boolean) {
				track.enabled = false;
				if (!commit) activeTake = undefined;
				processor.port.postMessage({ type: commit ? "commit" : "cancel" });
			},
			close,
		};
	} catch (error) {
		close();
		throw error;
	}
}

export function connectScribe(callbacks: {
	partial: (text: string) => void;
	committed: (text: string, finished: boolean) => void;
	// `retry` is true when only this hold failed and the microphone can stay on.
	failed: (error: string, retry: boolean) => void;
}) {
	const abort = new AbortController();
	const pending: AudioChunk[] = [];
	let socket: WebSocket | undefined;
	let ready = false;
	let commitSent = false;
	let timeout = window.setTimeout(
		() => fail("Scribe took too long to connect."),
		15_000,
	);

	function close() {
		if (abort.signal.aborted) return;
		abort.abort();
		window.clearTimeout(timeout);
		pending.length = 0;
		socket?.close();
	}

	function fail(message: string, retry = false) {
		if (abort.signal.aborted) return;
		close();
		callbacks.failed(message, retry);
	}

	function send({ audio, commit }: AudioChunk) {
		const base64 = btoa(String.fromCharCode(...new Uint8Array(audio)));
		socket?.send(
			JSON.stringify({
				message_type: "input_audio_chunk",
				audio_base_64: base64,
				sample_rate: sampleRate,
				commit,
			}),
		);
		if (commit) {
			commitSent = true;
			timeout = window.setTimeout(
				() => fail("Scribe took too long to commit the transcript."),
				15_000,
			);
		}
	}

	async function open() {
		try {
			const { token } = await mintSpeechToken(abort.signal);
			if (abort.signal.aborted) return;
			const url = new URL("wss://api.elevenlabs.io/v1/speech-to-text/realtime");
			url.search = new URLSearchParams({
				token,
				model_id: "scribe_v2_realtime",
				audio_format: "pcm_16000",
				commit_strategy: "manual",
			}).toString();
			socket = new WebSocket(url);
			socket.onerror = () => fail("Could not connect to Scribe.");
			socket.onclose = () => fail("Scribe closed the connection.");
			socket.onmessage = ({ data }) => {
				if (abort.signal.aborted) return;
				let message: { message_type?: string; text?: string } | null;
				try {
					message = JSON.parse(data);
				} catch {
					fail("Scribe sent an invalid message.");
					return;
				}
				if (!message?.message_type) {
					fail("Scribe sent an invalid message.");
					return;
				}
				switch (message.message_type) {
					case "session_started":
						window.clearTimeout(timeout);
						ready = true;
						for (const chunk of pending) send(chunk);
						pending.length = 0;
						break;
					case "partial_transcript":
					case "committed_transcript":
						if (typeof message.text !== "string") {
							fail("Scribe sent an invalid transcript.");
						} else if (message.message_type === "partial_transcript") {
							callbacks.partial(message.text);
						} else {
							if (commitSent) close();
							callbacks.committed(message.text, commitSent);
						}
						break;
					case "warning":
						break;
					// Errors about this recording only: the next hold can work.
					case "insufficient_audio_activity":
					case "commit_throttled":
					case "input_error":
						fail("Scribe could not transcribe that recording.", true);
						break;
					default:
						fail("Scribe could not transcribe this recording.");
				}
			};
		} catch (error) {
			if (error instanceof ApiError && error.status === 429)
				// Too many requests from this client: only this hold failed.
				fail(error.detail ?? "Too many requests.", true);
			else
				fail(
					error instanceof ApiError && error.status === 503
						? "Speech is unavailable on the server right now."
						: "Could not start Scribe.",
				);
		}
	}

	void open();
	return {
		add(chunk: AudioChunk) {
			if (abort.signal.aborted) return;
			if (ready) send(chunk);
			else pending.push(chunk);
		},
		close,
	};
}

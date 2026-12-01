import { env } from "#/env";

const sampleRate = 16_000;

export async function speechRequest(
	path: "/token" | "/synthesize",
	signal: AbortSignal,
	text?: string,
) {
	const response = await fetch(`${env.VITE_API_URL}/speech${path}`, {
		method: "POST",
		signal,
		...(text === undefined
			? {}
			: {
					headers: { "Content-Type": "application/json" },
					body: JSON.stringify({ text }),
				}),
	});
	if (!response.ok) {
		if (response.status === 404)
			throw new Error("Enable the API with CONSEQUENCE_SPEECH_SPIKE=1.");
		const body = await response.json().catch(() => null);
		throw new Error(
			typeof body?.detail === "string"
				? body.detail
				: `Speech request failed (HTTP ${response.status}).`,
		);
	}
	return response;
}

type AudioChunk = { audio: ArrayBuffer; commit: boolean };

export async function openMicrophone(
	signal: AbortSignal,
	onChunk: (chunk: AudioChunk) => void,
) {
	if (!navigator.mediaDevices?.getUserMedia)
		throw new Error("Microphone access requires HTTPS or localhost.");

	const context = new AudioContext({ sampleRate });
	let stream: MediaStream | undefined;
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
		await context.audioWorklet.addModule("/speech-spike-processor.js");
		signal.throwIfAborted();
		const processor = new AudioWorkletNode(context, "speech-spike", {
			channelCount: 1,
			channelCountMode: "explicit",
		});
		processor.port.onmessage = ({ data }: MessageEvent<AudioChunk>) =>
			onChunk(data);
		// The processor leaves its output silent.
		context.createMediaStreamSource(stream).connect(processor);
		processor.connect(context.destination);
		return {
			start() {
				track.enabled = true;
				processor.port.postMessage("start");
			},
			stop() {
				track.enabled = false;
				processor.port.postMessage("stop");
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
	failed: (error: string) => void;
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
		abort.abort();
		window.clearTimeout(timeout);
		pending.length = 0;
		socket?.close();
	}

	function fail(message: string) {
		if (abort.signal.aborted) return;
		close();
		callbacks.failed(message);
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
			const response = await speechRequest("/token", abort.signal);
			const { token } = await response.json();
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
						callbacks.partial(message.text ?? "");
						break;
					case "committed_transcript":
						if (commitSent) close();
						callbacks.committed(message.text ?? "", commitSent);
						break;
					case "warning":
						break;
					default:
						fail(`Scribe returned ${message.message_type}.`);
				}
			};
		} catch (error) {
			fail(error instanceof Error ? error.message : "Could not start Scribe.");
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

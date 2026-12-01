import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import {
	connectScribe,
	openMicrophone,
	speechRequest,
} from "#/lib/speech-spike";

export const Route = createFileRoute("/speech-spike")({
	head: () => ({ meta: [{ title: "Speech spike | Consequence" }] }),
	component: SpeechSpike,
});

type Capture = {
	setup?: AbortController;
	mic?: Awaited<ReturnType<typeof openMicrophone>>;
	scribe?: ReturnType<typeof connectScribe>;
	holding: boolean;
};

function closeCapture(capture: Capture) {
	capture.setup?.abort();
	capture.scribe?.close();
	capture.mic?.close();
	capture.setup = undefined;
	capture.scribe = undefined;
	capture.mic = undefined;
	capture.holding = false;
}

function SpeechSpike() {
	const captureRef = useRef<Capture>({ holding: false });
	const [phase, setPhase] = useState<
		"off" | "enabling" | "ready" | "holding" | "committing"
	>("off");
	const [micError, setMicError] = useState("");
	const [partial, setPartial] = useState("");
	const [committed, setCommitted] = useState("");

	const [text, setText] = useState(
		"The quick brown fox jumps over the lazy dog.",
	);
	const [synthesizing, setSynthesizing] = useState(false);
	const [speechStatus, setSpeechStatus] = useState("");
	const audioRef = useRef<HTMLAudioElement>(null);
	const playback = useRef<{ request?: AbortController; url?: string }>({});

	useEffect(() => {
		const capture = captureRef.current;
		const player = playback.current;
		return () => {
			closeCapture(capture);
			player.request?.abort();
			if (player.url) URL.revokeObjectURL(player.url);
		};
	}, []);

	async function enableMic() {
		const capture = captureRef.current;
		if (capture.setup || capture.mic) return;
		const setup = new AbortController();
		capture.setup = setup;
		setMicError("");
		setPhase("enabling");
		try {
			const mic = await openMicrophone(setup.signal, (chunk) =>
				capture.scribe?.add(chunk),
			);
			if (setup.signal.aborted) {
				mic.close();
				return;
			}
			capture.mic = mic;
			setPhase("ready");
		} catch (error) {
			if (!setup.signal.aborted) {
				setMicError(
					error instanceof Error
						? error.message
						: "Could not open the microphone.",
				);
				setPhase("off");
			}
		} finally {
			if (capture.setup === setup) capture.setup = undefined;
		}
	}

	function startHolding() {
		const capture = captureRef.current;
		if (!capture.mic || capture.scribe) return;
		setMicError("");
		setPartial("");
		setCommitted("");
		setPhase("holding");
		capture.holding = true;
		capture.scribe = connectScribe({
			partial: setPartial,
			committed(value, finished) {
				setPartial("");
				setCommitted((prior) => [prior, value].filter(Boolean).join(" "));
				if (finished) {
					capture.scribe = undefined;
					setPhase("ready");
				}
			},
			failed(message) {
				closeCapture(capture);
				setMicError(message);
				setPhase("off");
			},
		});
		capture.mic.start();
	}

	function release() {
		const capture = captureRef.current;
		if (!capture.holding) return;
		capture.holding = false;
		capture.mic?.stop();
		setPhase("committing");
	}

	async function speak() {
		const player = playback.current;
		const audio = audioRef.current;
		if (!audio || player.request) return;
		const request = new AbortController();
		player.request = request;
		setSynthesizing(true);
		setSpeechStatus("Generating audio…");
		try {
			const response = await speechRequest(
				"/synthesize",
				AbortSignal.any([request.signal, AbortSignal.timeout(20_000)]),
				text.trim(),
			);
			const blob = await response.blob();
			if (request.signal.aborted) return;
			if (player.url) URL.revokeObjectURL(player.url);
			player.url = URL.createObjectURL(blob);
			audio.src = player.url;
			await audio.play();
			if (!request.signal.aborted) setSpeechStatus("");
		} catch (error) {
			if (!request.signal.aborted)
				setSpeechStatus(
					error instanceof DOMException && error.name === "NotAllowedError"
						? "Audio is ready. Press Play to listen."
						: error instanceof Error
							? error.message
							: "Could not play speech.",
				);
		} finally {
			if (!request.signal.aborted) {
				player.request = undefined;
				setSynthesizing(false);
			}
		}
	}

	const buttonStyle =
		"rounded-md border px-3 py-2 font-medium hover:bg-muted disabled:opacity-50";

	return (
		<main className="mx-auto max-w-xl space-y-8 px-5 py-10">
			<h1 className="text-2xl font-semibold">ElevenLabs speech spike</h1>
			<section className="space-y-3">
				<h2 className="text-lg font-semibold">Speech to text</h2>
				<div className="flex flex-wrap gap-2">
					{phase === "off" ? (
						<button className={buttonStyle} type="button" onClick={enableMic}>
							Enable microphone
						</button>
					) : (
						<button
							className={buttonStyle}
							type="button"
							onClick={() => {
								closeCapture(captureRef.current);
								setPhase("off");
							}}
						>
							Disable microphone
						</button>
					)}
					<button
						className={`${buttonStyle} touch-none select-none aria-pressed:bg-muted`}
						type="button"
						disabled={phase === "off" || phase === "enabling"}
						aria-disabled={phase === "committing"}
						aria-pressed={phase === "holding"}
						aria-describedby="speech-spike-hold-help"
						onPointerDown={(event) => {
							if (!event.isPrimary || event.button !== 0 || phase !== "ready")
								return;
							event.currentTarget.setPointerCapture(event.pointerId);
							startHolding();
						}}
						onPointerUp={(event) => {
							if (event.currentTarget.hasPointerCapture(event.pointerId))
								release();
						}}
						onLostPointerCapture={release}
						onKeyDown={(event) => {
							if (event.key !== " " && event.key !== "Enter") return;
							event.preventDefault();
							if (!event.repeat) startHolding();
						}}
						onKeyUp={(event) => {
							if (event.key !== " " && event.key !== "Enter") return;
							event.preventDefault();
							release();
						}}
						onBlur={release}
					>
						Hold to talk
					</button>
				</div>
				<p
					id="speech-spike-hold-help"
					className="text-sm text-muted-foreground"
				>
					Hold the button, Space, or Enter while speaking. Release to commit.
				</p>
				<output className="block">
					{phase === "enabling" && "Opening the microphone…"}
					{phase === "holding" && "Recording…"}
					{phase === "committing" && "Committing transcript…"}
				</output>
				{micError && <p role="alert">{micError}</p>}
				<dl className="space-y-2 break-words">
					<div>
						<dt className="font-medium">Partial transcript</dt>
						<dd>{partial || "—"}</dd>
					</div>
					<div>
						<dt className="font-medium">Committed transcript</dt>
						<dd aria-live="polite">{committed || "—"}</dd>
					</div>
				</dl>
			</section>
			<section className="space-y-3">
				<h2 className="text-lg font-semibold">Text to speech</h2>
				<form
					className="space-y-3"
					onSubmit={(event) => {
						event.preventDefault();
						void speak();
					}}
				>
					<label className="block" htmlFor="speech-spike-text">
						Text to synthesize
					</label>
					<textarea
						id="speech-spike-text"
						className="block w-full rounded-md border p-2"
						rows={3}
						value={text}
						maxLength={1000}
						onChange={(event) => setText(event.target.value)}
					/>
					<button
						className={buttonStyle}
						type="submit"
						disabled={synthesizing || !text.trim()}
					>
						Speak
					</button>
				</form>
				<output className="block">{speechStatus}</output>
				{/* biome-ignore lint/a11y/useMediaCaption: The spoken text is entered in the form above. */}
				<audio ref={audioRef} controls aria-label="Synthesized audio" />
			</section>
		</main>
	);
}

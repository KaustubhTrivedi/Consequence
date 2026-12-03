import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import {
	ApiError,
	fetchCapabilities,
	MAX_LINE_CHARS,
	synthesizeSpeech,
} from "#/lib/api";
import { connectScribe, openMicrophone } from "#/lib/speech";

type Capture = {
	setup?: AbortController;
	mic?: Awaited<ReturnType<typeof openMicrophone>>;
	scribe?: ReturnType<typeof connectScribe>;
	press?: number | string;
};

function cancelSpeech(capture: Capture) {
	capture.press = undefined;
	capture.scribe?.close();
	capture.scribe = undefined;
	capture.mic?.stop(false);
}

function closeMicrophone(capture: Capture) {
	cancelSpeech(capture);
	capture.setup?.abort();
	capture.setup = undefined;
	capture.mic?.close();
	capture.mic = undefined;
}

type Playback = {
	element?: HTMLAudioElement;
	request?: AbortController;
	url?: string;
};

function clearPlayback(player: Playback) {
	player.request?.abort();
	player.request = undefined;
	player.element?.pause();
	player.element?.removeAttribute("src");
	if (player.url) URL.revokeObjectURL(player.url);
	player.url = undefined;
}

// The reply element now speaking. A new reply, from this call or the next, cuts the one before it off.
let speaking: HTMLAudioElement | null = null;

// Scribe commits on its own after about 36 s, so a hold is released before then.
const MAX_HOLD_MS = 30_000;

/**
 * Push-to-talk and reply playback for one call. Once `live` is false (the call has closed) the microphone
 * closes, but a reply still loading or playing carries on, so a goodbye can be heard or replayed.
 */
export function useConversationVoice(conversationId: string, live: boolean) {
	const queryClient = useQueryClient();
	const holdTimer = useRef<number | undefined>(undefined);
	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilities(signal),
		staleTime: Number.POSITIVE_INFINITY,
	});
	const capture = useRef<Capture>({});
	const playback = useRef<Playback>({});
	const audio = useRef<HTMLAudioElement>(null);
	const [phase, setPhase] = useState<
		"off" | "enabling" | "ready" | "holding" | "committing"
	>("off");
	const [partial, setPartial] = useState("");
	const [note, setNote] = useState("");
	const [audioNote, setAudioNote] = useState("");
	const [hasAudio, setHasAudio] = useState(false);
	const [loadingAudio, setLoadingAudio] = useState(false);
	const [playing, setPlaying] = useState(false);
	const available = capabilities.data?.voice === true;

	useEffect(() => {
		const mic = capture.current;
		const player = playback.current;
		function onBlur() {
			if (mic.press === undefined) return;
			cancelSpeech(mic);
			setPartial("");
			setPhase("ready");
		}
		window.addEventListener("blur", onBlur);
		return () => {
			window.removeEventListener("blur", onBlur);
			closeMicrophone(mic);
			clearPlayback(player);
		};
	}, []);

	// The call closed (the Character ended it, it ran out of exchanges, or the Timeline ended): the
	// microphone closes. Playback is left alone.
	useEffect(() => {
		if (live) return;
		window.clearTimeout(holdTimer.current);
		closeMicrophone(capture.current);
		setPartial("");
		setNote("");
		setPhase("off");
	}, [live]);

	async function enableMicrophone() {
		const mic = capture.current;
		if (!available || mic.setup || mic.mic) return;
		const setup = new AbortController();
		mic.setup = setup;
		setNote("");
		setPhase("enabling");
		try {
			const opened = await openMicrophone(setup.signal, (chunk) =>
				mic.scribe?.add(chunk),
			);
			if (setup.signal.aborted) {
				opened.close();
				return;
			}
			mic.mic = opened;
			setPhase("ready");
		} catch (error) {
			if (setup.signal.aborted) return;
			const detail =
				error instanceof DOMException && error.name === "NotAllowedError"
					? "Microphone permission was denied."
					: error instanceof DOMException && error.name === "NotFoundError"
						? "No microphone was found."
						: error instanceof Error && !(error instanceof DOMException)
							? error.message
							: "The microphone could not be opened.";
			setNote(`${detail} You can still type.`);
			setPhase("off");
		} finally {
			if (mic.setup === setup) mic.setup = undefined;
		}
	}

	function cancelRecording() {
		const mic = capture.current;
		if (!mic.scribe) return;
		cancelSpeech(mic);
		setPartial("");
		setPhase("ready");
	}

	function disableMicrophone() {
		closeMicrophone(capture.current);
		clearPlayback(playback.current);
		setHasAudio(false);
		setLoadingAudio(false);
		setPlaying(false);
		setAudioNote("");
		setPartial("");
		setNote("");
		setPhase("off");
	}

	function hold(press: number | string, onTranscript: (line: string) => void) {
		const mic = capture.current;
		const player = playback.current;
		if (
			!mic.mic ||
			mic.scribe ||
			player.request ||
			audio.current?.paused === false
		)
			return false;
		setNote("");
		setPartial("");
		setPhase("holding");
		mic.press = press;
		const parts: string[] = [];
		mic.scribe = connectScribe({
			partial: (line) => setPartial([...parts, line].join(" ").trim()),
			committed(value, finished) {
				if (value.trim()) parts.push(value.trim());
				const line = parts.join(" ");
				if (!finished) {
					setPartial(line);
					return;
				}
				cancelRecording();
				if (!line)
					setNote("No speech was detected. Try again or type a message.");
				else if (Array.from(line).length > MAX_LINE_CHARS)
					setNote("That transcript was too long. Try a shorter message.");
				else onTranscript(line);
			},
			failed(message, retry) {
				window.clearTimeout(holdTimer.current);
				if (retry) {
					cancelRecording();
					setNote(`${message} Try again, or type.`);
					return;
				}
				disableMicrophone();
				setNote(`${message} You can still type.`);
				// Speech may have been switched off on the server since capabilities were read.
				void queryClient.invalidateQueries({ queryKey: ["capabilities"] });
			},
		});
		mic.mic.start();
		window.clearTimeout(holdTimer.current);
		holdTimer.current = window.setTimeout(() => release(press), MAX_HOLD_MS);
		return true;
	}

	function release(press: number | string) {
		const mic = capture.current;
		if (mic.press !== press) return;
		window.clearTimeout(holdTimer.current);
		mic.press = undefined;
		mic.mic?.stop(true);
		setPhase("committing");
	}

	/**
	 * Speak a reply. In live play it needs the microphone enabled (speaking back is part of talking). A scripted
	 * call has no microphone, so it passes `withoutMicrophone`: the trainee's click on Next allows the sound.
	 */
	async function playReply(text: string, withoutMicrophone = false) {
		const player = playback.current;
		const element = audio.current;
		// The stored stand-in for a silent reply ("…") is never spoken.
		const spoken = text.trim();
		if (
			!available ||
			(!capture.current.mic && !withoutMicrophone) ||
			!element ||
			!spoken ||
			spoken === "…"
		)
			return;
		clearPlayback(player);
		const request = new AbortController();
		player.element = element;
		player.request = request;
		setHasAudio(false);
		setAudioNote("");
		setLoadingAudio(true);
		try {
			const blob = await synthesizeSpeech(
				conversationId,
				text,
				AbortSignal.any([request.signal, AbortSignal.timeout(20_000)]),
			);
			if (request.signal.aborted) return;
			player.url = URL.createObjectURL(blob);
			element.src = player.url;
			setHasAudio(true);
			await element.play();
		} catch (error) {
			if (request.signal.aborted) return;
			if (error instanceof ApiError && error.status === 503) {
				// Speech was switched off on the server (a daily cap, or the key) since capabilities were read:
				// route to text mode as the token path does, and read them again.
				disableMicrophone();
				setNote("Speech is unavailable right now. You can still type.");
				void queryClient.invalidateQueries({ queryKey: ["capabilities"] });
				return;
			}
			setAudioNote(
				error instanceof DOMException && error.name === "NotAllowedError"
					? "Press Play to hear the reply."
					: error instanceof ApiError && error.status === 429 && error.detail
						? error.detail
						: "The reply audio could not be played.",
			);
		} finally {
			if (!request.signal.aborted) {
				player.request = undefined;
				setLoadingAudio(false);
			}
		}
	}

	return {
		available,
		checking: capabilities.isPending,
		phase,
		partial,
		note,
		audioNote,
		hasAudio,
		audio,
		audioBusy: loadingAudio || playing,
		setPlaying,
		enableMicrophone,
		disableMicrophone,
		hold,
		release,
		cancelHold(press: number | string) {
			if (capture.current.press === press) cancelRecording();
		},
		cancelRecording,
		playReply,
	};
}

export function ConversationVoiceControls({
	voice,
	busy,
	onTranscript,
}: {
	voice: ReturnType<typeof useConversationVoice>;
	busy: boolean;
	onTranscript: (line: string) => void;
}) {
	const help = useId();
	if (voice.checking) return null;
	if (!voice.available)
		return (
			<p className="text-gray-600">
				Voice is off because speech isn't configured on the server (or it
				couldn't be reached). You can type below.
			</p>
		);

	const ready = voice.phase === "ready" && !busy && !voice.audioBusy;
	return (
		<div className="flex flex-col gap-2">
			{voice.phase === "off" ? (
				<button
					type="button"
					onClick={() => void voice.enableMicrophone()}
					className="self-start rounded border px-3 py-1.5 hover:bg-gray-100"
				>
					Enable microphone
				</button>
			) : voice.phase !== "enabling" ? (
				<div className="flex flex-wrap gap-2">
					<button
						type="button"
						aria-disabled={!ready && voice.phase !== "holding"}
						aria-pressed={voice.phase === "holding"}
						aria-describedby={help}
						className="touch-none select-none rounded border px-3 py-1.5 hover:bg-gray-100 aria-disabled:opacity-50 aria-pressed:bg-gray-200"
						onPointerDown={(event) => {
							if (!event.isPrimary || event.button !== 0 || !ready) return;
							if (voice.hold(event.pointerId, onTranscript))
								event.currentTarget.setPointerCapture(event.pointerId);
						}}
						onPointerUp={(event) => voice.release(event.pointerId)}
						onLostPointerCapture={(event) => voice.cancelHold(event.pointerId)}
						onPointerCancel={(event) => voice.cancelHold(event.pointerId)}
						onKeyDown={(event) => {
							if (event.key !== " " && event.key !== "Enter") return;
							event.preventDefault();
							if (!event.repeat && ready) voice.hold(event.key, onTranscript);
						}}
						onKeyUp={(event) => {
							if (event.key !== " " && event.key !== "Enter") return;
							event.preventDefault();
							voice.release(event.key);
						}}
						onBlur={() => {
							voice.cancelHold(" ");
							voice.cancelHold("Enter");
						}}
					>
						Hold to talk
					</button>
					<button
						type="button"
						onClick={voice.disableMicrophone}
						className="rounded border px-3 py-1.5 hover:bg-gray-100"
					>
						Disable microphone
					</button>
					<p className="w-full text-xs text-gray-600" id={help}>
						Hold the button, Space, or Enter. Release to send.
					</p>
				</div>
			) : null}
			<output className="empty:hidden">
				{voice.phase === "enabling" && "Opening microphone…"}
				{voice.phase === "holding" && "Listening…"}
				{voice.phase === "committing" && "Transcribing…"}
			</output>
			{voice.partial && (
				<p className="break-words text-gray-600">{voice.partial}</p>
			)}
			{voice.note && <output>{voice.note}</output>}
		</div>
	);
}

/**
 * The Character's spoken reply, with its Play control and any playback note. Render it outside anything
 * that unmounts when the call closes, so the last reply (often a goodbye) stays playable, and a reply
 * whose autoplay was blocked still shows Play.
 */
export function ConversationReplyAudio({
	voice,
}: {
	voice: ReturnType<typeof useConversationVoice>;
}) {
	return (
		<>
			{voice.audioNote && (
				<output className="px-4 pb-2">{voice.audioNote}</output>
			)}
			{/* biome-ignore lint/a11y/useMediaCaption: the reply is shown in the Transcript above. */}
			<audio
				ref={voice.audio}
				hidden={
					!voice.hasAudio ||
					voice.phase === "holding" ||
					voice.phase === "committing"
				}
				className="w-full px-4 pb-2"
				controls
				aria-label="Character reply"
				onPlay={(event) => {
					if (speaking && speaking !== event.currentTarget) speaking.pause();
					speaking = event.currentTarget;
					voice.cancelRecording();
					voice.setPlaying(true);
				}}
				onPause={() => voice.setPlaying(false)}
				onEnded={() => voice.setPlaying(false)}
				onError={() => voice.setPlaying(false)}
			/>
		</>
	);
}

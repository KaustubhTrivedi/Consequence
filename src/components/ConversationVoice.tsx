import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import {
	ApiError,
	fetchCapabilities,
	loadSpeech,
	MAX_LINE_CHARS,
	synthesizeSpeech,
} from "#/lib/api";
import { ReplyQueue } from "#/lib/replyQueue";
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
	url?: string;
	active?: AbortSignal;
	replayPending?: boolean;
	mounted?: boolean;
};

function clearPlayback(player: Playback) {
	player.element?.pause();
	player.element?.removeAttribute("src");
	player.element?.load();
	player.element = undefined;
	if (player.url) URL.revokeObjectURL(player.url);
	player.url = undefined;
}

export function useReplyQueue(timelineId: string) {
	const [queue] = useState(() => new ReplyQueue());
	// Drop audio when leaving this Timeline, even if a goodbye outlives its card.
	// biome-ignore lint/correctness/useExhaustiveDependencies: a Timeline change ends its queue.
	useEffect(() => () => queue.interrupt(), [queue, timelineId]);
	return queue;
}

// Scribe commits on its own after about 36 s, so a hold is released before then.
const MAX_HOLD_MS = 30_000;

/**
 * Push-to-talk and reply playback for one call. Once `live` is false (the call has closed) the microphone
 * closes, but a reply still loading or playing carries on, so a goodbye can be heard or replayed.
 */
export function useConversationVoice(
	conversationId: string,
	live: boolean,
	queue: ReplyQueue,
) {
	const queryClient = useQueryClient();
	const holdTimer = useRef<number | undefined>(undefined);
	const capabilities = useQuery({
		queryKey: ["capabilities"],
		queryFn: ({ signal }) => fetchCapabilities(signal),
		staleTime: Number.POSITIVE_INFINITY,
	});
	const capture = useRef<Capture>({});
	const playback = useRef<Playback>({});
	const [phase, setPhase] = useState<
		"off" | "enabling" | "ready" | "holding" | "committing"
	>("off");
	const [partial, setPartial] = useState("");
	const [note, setNote] = useState("");
	const [audioNote, setAudioNote] = useState("");
	const [hasAudio, setHasAudio] = useState(false);
	const [audioState, setAudioState] = useState<
		"idle" | "preparing" | "speaking"
	>("idle");
	const available = capabilities.data?.voice === true;

	useEffect(() => {
		const mic = capture.current;
		const player = playback.current;
		player.mounted = true;
		function onBlur() {
			if (mic.press === undefined) return;
			cancelSpeech(mic);
			setPartial("");
			setPhase("ready");
		}
		window.addEventListener("blur", onBlur);
		return () => {
			window.removeEventListener("blur", onBlur);
			window.clearTimeout(holdTimer.current);
			closeMicrophone(mic);
			player.mounted = false;
			if (!player.active) clearPlayback(player);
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
		// A closed call, or one being switched away from, never opens the microphone again.
		if (
			!available ||
			!live ||
			queue.isAway(conversationId) ||
			mic.setup ||
			mic.mic
		)
			return;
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
		window.clearTimeout(holdTimer.current);
		cancelSpeech(mic);
		setPartial("");
		setPhase("ready");
	}

	function disableMicrophone() {
		window.clearTimeout(holdTimer.current);
		closeMicrophone(capture.current);
		setPartial("");
		setNote("");
		setPhase("off");
	}

	function hold(press: number | string, onTranscript: (line: string) => void) {
		const mic = capture.current;
		// A call being left for another can't start a capture during the handoff.
		if (!live || !mic.mic || mic.scribe || queue.isAway(conversationId))
			return false;
		queue.interrupt();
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

	/** Playback uses an Audio object so a goodbye can finish after its call card leaves the screen. */
	function playReply(
		text: string,
		withoutMicrophone = false,
		turn = queue.signal,
	) {
		const player = playback.current;
		const spoken = text.trim();
		if (
			!available ||
			(!capture.current.mic && !withoutMicrophone) ||
			!player.mounted ||
			!spoken ||
			spoken === "…" ||
			turn.aborted ||
			queue.isAway(conversationId)
		)
			return;

		void queue.enqueue(
			async () => {
				clearPlayback(player);
				const element = new Audio();
				player.element = element;
				player.active = turn;
				setAudioState("preparing");
				setHasAudio(false);
				setAudioNote("");

				const cancel = () => {
					clearPlayback(player);
					setAudioState("idle");
					setHasAudio(false);
					setAudioNote("");
				};
				turn.addEventListener("abort", cancel, { once: true });
				const loading = new AbortController();
				const signal = AbortSignal.any([
					turn,
					loading.signal,
					AbortSignal.timeout(20_000),
				]);
				const playing = new AbortController();
				let done: Promise<void> | undefined;
				try {
					const response = await synthesizeSpeech(conversationId, text, signal);
					await loadSpeech(
						response,
						(source) => {
							if (player.url) URL.revokeObjectURL(player.url);
							player.url = URL.createObjectURL(source);
							element.src = player.url;
						},
						() => {
							setHasAudio(true);
							done = play(element, AbortSignal.any([turn, playing.signal]));
						},
						signal,
					);
					await done;
				} catch (error) {
					if (turn.aborted) return;
					cancel();
					if (error instanceof ApiError && error.status === 503) {
						closeMicrophone(capture.current);
						setPartial("");
						setPhase("off");
						setNote("Speech is unavailable right now. You can still type.");
						void queryClient.invalidateQueries({ queryKey: ["capabilities"] });
					} else {
						setAudioNote(
							error instanceof ApiError && error.status === 429 && error.detail
								? error.detail
								: "The reply audio could not be played.",
						);
					}
				} finally {
					turn.removeEventListener("abort", cancel);
					loading.abort();
					playing.abort();
					if (player.active === turn) {
						player.active = undefined;
						if (!player.mounted) clearPlayback(player);
						if (!turn.aborted) setAudioState("idle");
					}
				}
			},
			turn,
			conversationId,
		);
	}

	async function play(element: HTMLAudioElement, signal: AbortSignal) {
		if (signal.aborted) return;
		const listeners = new AbortController();
		const options = { signal: listeners.signal };
		const ended = new Promise<void>((resolve) => {
			for (const event of ["ended", "pause", "error"]) {
				element.addEventListener(event, () => resolve(), options);
			}
			signal.addEventListener("abort", () => resolve(), options);
		});
		element.addEventListener(
			"playing",
			() => {
				if (!signal.aborted) setAudioState("speaking");
			},
			options,
		);
		try {
			// A browser may wait for enough buffered audio before play() resolves.
			await Promise.race([element.play(), ended]);
			await ended;
			if (element.error && !signal.aborted)
				setAudioNote("The reply audio could not be played.");
		} catch (error) {
			if (!signal.aborted) {
				setAudioNote(
					error instanceof DOMException && error.name === "NotAllowedError"
						? "Press Play to hear the reply."
						: "The reply audio could not be played.",
				);
			}
		} finally {
			listeners.abort();
			if (!signal.aborted) setAudioState("idle");
		}
	}

	function replay() {
		const player = playback.current;
		const element = player.element;
		if (
			!element ||
			player.active ||
			player.replayPending ||
			queue.isAway(conversationId)
		)
			return;
		const turn = queue.signal;
		player.replayPending = true;
		void queue
			.enqueue(
				async () => {
					if (player.element !== element) return;
					player.active = turn;
					setAudioNote("");
					const cancel = () => {
						element.pause();
						setAudioState("idle");
					};
					turn.addEventListener("abort", cancel, { once: true });
					try {
						await play(element, turn);
					} finally {
						turn.removeEventListener("abort", cancel);
						player.active = undefined;
						if (!player.mounted) clearPlayback(player);
					}
				},
				turn,
				conversationId,
			)
			.finally(() => {
				player.replayPending = false;
			});
	}

	return {
		available,
		checking: capabilities.isPending,
		phase,
		partial,
		note,
		audioNote,
		hasAudio,
		audioState,
		replySignal: () => queue.signal,
		interrupt: () => queue.interrupt(),
		replay,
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

	const ready = voice.phase === "ready" && !busy;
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
						{voice.audioState === "speaking"
							? "Hold to interrupt"
							: "Hold to talk"}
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

/** The reply status and controls remain visible if the Character closes the call. */
export function ConversationReplyAudio({
	voice,
	thinking = false,
}: {
	voice: ReturnType<typeof useConversationVoice>;
	thinking?: boolean;
}) {
	const status =
		voice.audioState === "speaking"
			? "Speaking…"
			: voice.audioState === "preparing"
				? "Preparing audio…"
				: thinking
					? "Thinking…"
					: "";
	return (
		<>
			<output className="block px-4 pb-2 empty:hidden">{status}</output>
			{voice.audioNote && (
				<output className="px-4 pb-2">{voice.audioNote}</output>
			)}
			{voice.hasAudio && voice.audioState === "idle" && (
				<button
					type="button"
					className="mx-4 mb-2 rounded border px-3 py-1.5"
					onClick={voice.replay}
				>
					Play reply
				</button>
			)}
			{voice.audioState !== "idle" && (
				<button
					type="button"
					className="mx-4 mb-2 rounded border px-3 py-1.5"
					onClick={voice.interrupt}
				>
					Stop audio
				</button>
			)}
		</>
	);
}

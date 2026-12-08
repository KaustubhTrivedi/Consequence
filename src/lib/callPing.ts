// The short ping when a new caller starts waiting: two soft tones made with Web Audio (no audio file). Browsers
// block sound until the page has had a user gesture, so the ping stays silent until `unlock` runs inside one.

/** The parts of an AudioContext the ping uses. */
export interface PingContext {
	readonly state: string;
	readonly currentTime: number;
	readonly destination: unknown;
	resume(): Promise<void>;
	createOscillator(): {
		type: string;
		frequency: { setValueAtTime(value: number, time: number): unknown };
		connect(node: unknown): unknown;
		start(when: number): void;
		stop(when: number): void;
	};
	createGain(): {
		gain: {
			setValueAtTime(value: number, time: number): unknown;
			exponentialRampToValueAtTime(value: number, time: number): unknown;
		};
		connect(node: unknown): unknown;
	};
}

function browserContext(): PingContext | undefined {
	if (typeof window === "undefined") return undefined;
	const Context =
		window.AudioContext ??
		(window as unknown as { webkitAudioContext?: typeof AudioContext })
			.webkitAudioContext;
	return Context ? (new Context() as unknown as PingContext) : undefined;
}

// The two tones (Hz) and how long each sounds (s): short and quiet, so it never covers a Character speaking.
const TONES = [880, 1175];
const TONE_SECONDS = 0.12;
const VOLUME = 0.08;

export class CallPing {
	private context?: PingContext;
	private unlocking?: Promise<void>;
	/** True while the page may make sound: a gesture started the audio context and the browser hasn't suspended it. */
	get unlocked(): boolean {
		return this.context?.state === "running";
	}

	private readonly create: () => PingContext | undefined;

	constructor(create: () => PingContext | undefined = browserContext) {
		this.create = create;
	}

	/**
	 * Call from inside a user gesture (a click or key press): the browser lets the audio context start only then.
	 * Safe to call on every gesture: it does nothing while the context runs, and resumes one the browser suspended.
	 */
	unlock(): Promise<void> {
		if (this.unlocked) return Promise.resolve();
		if (this.unlocking) return this.unlocking;
		try {
			this.context ??= this.create();
		} catch {
			return Promise.resolve();
		}
		const context = this.context;
		if (!context) return Promise.resolve();
		this.unlocking = context
			.resume()
			.catch(() => {
				// Still blocked: the next gesture tries again.
			})
			.finally(() => {
				this.unlocking = undefined;
			});
		return this.unlocking;
	}

	/** Sound the ping now. Returns whether it sounded: never before a gesture has unlocked audio. */
	play(): boolean {
		const context = this.context;
		if (!context || !this.unlocked) return false;
		const start = context.currentTime;
		TONES.forEach((frequency, i) => {
			const at = start + i * TONE_SECONDS;
			const tone = context.createOscillator();
			const gain = context.createGain();
			tone.type = "sine";
			tone.frequency.setValueAtTime(frequency, at);
			gain.gain.setValueAtTime(VOLUME, at);
			gain.gain.exponentialRampToValueAtTime(0.0001, at + TONE_SECONDS);
			tone.connect(gain);
			gain.connect(context.destination);
			tone.start(at);
			tone.stop(at + TONE_SECONDS);
		});
		return true;
	}
}

export const PREFLIGHT_COPY = {
	heading: "Before you start",
	status: {
		ready: "Ready",
		checking: "Checking",
		unavailable: "Unavailable",
		action: "Needs action",
	},
	pill: {
		checking: "Checking…",
		offline: "Server unreachable",
		live: (voice: boolean) =>
			`${voice ? "Voice on" : "Text only"} · Live model`,
		scripted: (voice: boolean) =>
			`Scripted · ${voice ? "with audio" : "no audio"}`,
	},
	server: {
		label: "Scenario server",
		checking: "Contacting the server…",
		ready: "Connected.",
		down: "Can't reach the server. The scenario can't start until it's reachable.",
		retry: "Retry",
		recheck: "Check again",
	},
	// Each mode written with both flags: a scripted call moves on with Next, so nobody speaks or types in it.
	voice: {
		label: "Voice",
		live: "Voice is on: you'll talk to people out loud.",
		liveOff: "Voice is off. You can still type your replies.",
		scripted:
			"Calls are scripted, so you won't speak or type: you'll hear each line and press Next.",
		scriptedOff:
			"Voice is off and calls are scripted: you'll read each line and press Next.",
	},
	model: {
		label: "Characters",
		live: "Live model: people answer in their own words.",
		scripted:
			"Scripted mode: no live model, so each call plays from a written script and moves on when you press Next. The scenario still validates each agreement.",
	},
	lastKnown: (text: string) => `Last known: ${text}`,
	unknown: "Unknown until the server is reachable.",
	mic: {
		label: "Microphone",
		idle: "Check that your microphone picks you up. Say something when the meter appears.",
		check: "Check microphone",
		again: "Check again",
		listening: "Listening… say something.",
		heard: "Your microphone picks you up.",
		silent:
			"We barely heard anything. Your microphone may be muted, too far away, or the wrong device. You can still start.",
		denied: "Microphone permission was denied.",
		missing: "No microphone was found.",
		failed: "The microphone could not be opened.",
		fallback: "You can still type.",
		notUsed: "Scripted calls don't use the microphone.",
		level: "Microphone level",
	},
	headphones:
		"Wear headphones if you can, so the people you talk to don't hear themselves through your speakers.",
	fallback: {
		offline: "The scenario can't start until the server is reachable.",
		text: "Voice is off: you'll type instead of speak.",
		noMic: "No working microphone: you can type instead of speak.",
		scripted: (voice: boolean) =>
			`Scripted calls: press Next to move each call on${voice ? "; you'll hear each line" : ""}.`,
	},
} as const;

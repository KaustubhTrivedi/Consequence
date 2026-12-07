// Lets `node --test` load the app's TypeScript modules without a bundler: `#/…` imports resolve to the
// `.ts`/`.tsx` file under src/ (as Vite does), and `#/env`, which reads Vite's import.meta.env, is
// replaced by a fixed test value. Used by `npm test`; nothing else depends on it.
import { statSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const src = fileURLToPath(new URL("../../src/", import.meta.url));
const envStub = new URL("./env.mjs", import.meta.url).href;

registerHooks({
	resolve(specifier, context, nextResolve) {
		if (specifier === "#/env") return { url: envStub, shortCircuit: true };
		if (specifier.startsWith("#/")) {
			const base = src + specifier.slice(2);
			for (const candidate of [base, `${base}.ts`, `${base}.tsx`])
				if (statSync(candidate, { throwIfNoEntry: false })?.isFile())
					return { url: pathToFileURL(candidate).href, shortCircuit: true };
		}
		return nextResolve(specifier, context);
	},
});

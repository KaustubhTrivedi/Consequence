# Consequence

> Every decision changes the world. Every alternative future can be explored.

Consequence is an open-source, graph-native simulation engine for AI-powered interactive experiences, built for the Relate by Neo4j Hackathon. People and AI agents act in a persistent, interconnected simulated world. Each decision produces deterministic, cascading and explainable consequences, and every one of them is stored in the graph with its cause.

**The LLM proposes. Consequence decides.** An LLM may turn "move the Lees somewhere dry" into a structured Action, but that Action is an untrusted proposal. The engine validates it against the world, applies it, runs the Rules that make the world react, and records every step. Replay and store regeneration never call an LLM.

## Use case

Standard LLM roleplay and training simulations forget prior promises, drift out of character, and produce outcomes with no audit trail. Consequence is built for **trainee managers, incident commanders, and AI agent developers** who need to practise high-stakes calls without risking a real booking, customer, or outage. Because every promise, room, policy, and reaction lives in a connected graph, you can trace why anything happened and rewind to see how an alternative decision changes who gets helped and who gets hurt.

## How it uses Relate

- **Mode:** `single file`
- **Why this mode:** One persistent `.rl` file holds an entire `Run`—including forked `Timeline`s, causal `Event` chains, `Conversation`s, and `ScoreLine`s—in a self-contained, zero-server artifact that can be committed to Git, copied safely without affecting the original, and queried directly with Cypher (see [ADR-0002](docs/adr/0002-embedded-relate-single-writer.md) and [ADR-0003](docs/adr/0003-branches-copy-world-within-one-store.md)).
- **What the graph models:** Domain entities (`Guest`, `Room`, `Staff`, `Reservation`, `Policy`, `Hotel`, or `Incident`, `Promise`, `Artifact`, `Signal`, `Scar`) connected to simulation history (`Run`, `Timeline`, `Turn`, `Conversation`, `Action`, `Event`, `ScoreLine`) via `CAUSED_BY`, `ORIGINATED_IN`, `AFFECTED`, `AGREED_IN`, `KEPT_WAITING`, `FORKED_FROM`, and `EVIDENCED_BY`.

## Where the data lives

- **`data/hotel-crisis.rl`** — committed persistent Relate single-file store for the Hotel Crisis demo (`Main` vs. `Branch 1`, forked at Turn 0).
- **`data/pulsemetrics.rl`** — committed persistent Relate single-file store for the PulseMetrics Incident Commander demo (`The Steady Hand` vs. `The Broken Trust`).
- **`data/working.rl`** — default local working store when running the app (gitignored; override with `CONSEQUENCE_STORE`).

## Flagship: PulseMetrics: Tuesday, 2:14 PM

At 2:14 PM an automated schema migration locks PulseMetrics' primary ingestion cluster. You are the Incident Commander: you don't write the fix, you hold the perimeter around Priya, the only SRE who can roll it back, while Devon (PR), Marcus (Sales), Sarah Chen (Acme Logistics, a $450k renewal, 15 minutes from a live board demo) and Elena (the CEO) close in. Play is free-form voice or text; time moves only in fixed beats (2:17, 2:19, 2:20, 2:24, 2:29 ... 2:36), when you let the clock run. The full design is [docs/scenarios/pulsemetrics-v7.md](docs/scenarios/pulsemetrics-v7.md).

All authoritative state is in the graph: the `(:Incident)` holds the beat clock, the monotonic `seq`, the real ETA and the sticky scar flags; every promise is a `(:Promise)` and every public post an `(:Artifact)`, with revisions linked by `SUPERSEDES`; fallout is a `(:Signal)` that `REACHED` each node it got to (an HN thread reaches Northstar Ventures and Elena); each scar is a `(:Scar)` that `SCARS` the Incident and links `FROM` its cause. Characters know only what they are `AWARE_OF`, what `REACHED` them, or what they `OWNS_RECOVERY` of, and their briefings are read from that subgraph with Cypher. The security-verification `coalesce` and the sequence-based bluff check are the spec's Cypher, scoped to the Timeline. A two-step classifier picks the ending (The Steady Hand, The Papered-Over Crack, The Broken Trust, The Meltdown) from graph state, then applies Elena's Wave 3 modifier, and the post-mortem narration is assembled from the same state.

The committed store `data/pulsemetrics.rl` holds one finished Run: Main plays the committed scripted calls to **The Steady Hand** (100), and Branch 1, forked at 2:17 PM as Devon's draft lands, posts the 2:32 draft, puts Marcus off and tells Sarah 2:32 with an unverified "your data is safe", ending in **The Broken Trust** (30). PulseMetrics lives only in `src/consequence/scenarios/pulsemetrics.py`.

## Showcase: Hotel Crisis Simulator

A burst pipe floods floor 2 an hour before a VIP wedding party checks in. You manage guests, rooms, reservations, staff, policies and a budget. Each Turn is one decision plus its whole Cascade: moving a guest costs them satisfaction, unhappy guests cost reputation, an unhappy enough guest may post a bad review (a seeded chance), and when the party arrives each reservation is honoured, upgraded or bumped. At the end the Timeline is scored on five Objectives, and each Score line points at the Events that earned it.

The demo store holds one finished Run with two Timelines, each played through voice-style calls with the hotel's cast (the maintenance technician, the Lee family, the housekeeper and the wedding party lead). The calls are scripted: no model or voice is involved, and each agreement is an ordinary Action that the engine validates and cascades.

| | Main | Branch 1 (forked at the first decision) |
|---|---|---|
| The technician's call (Turn 0) | Standard contractor (500, 120 min) with the technician assisting | Emergency contractor (1500, 20 min) with the technician assisting |
| Flood repaired before the party? | no | yes, in Turn 2 |
| Then | The Lees move to Room 303, the lead accepts Suite 501, and the housekeeper spends her last regular hours helping the Lees | The trainee refunds part of the Lees’ room charge, offers the wedding party dinner and has Suite 501 prepared for overflow |
| Wedding party reservations | 203 and 204 bumped at arrival. Reservation 202 waits for Suite 501, then checks in after the housekeeper works overtime | 202 honoured, 203 upgraded to Suite 501, 204 bumped |
| VIP guests' satisfaction | 20, 20, 70 | 100, 20, 100 |
| Budget left | 4200 | 3250 |
| **Score (of 100)** | **57** | **77 (+20)** |

The party arrives at T+60 in both Timelines. Main stays open for two more Turns because housekeeping still needs to prepare the promised suite. Delaying the handoff costs the lead 15 satisfaction, and completing it at T+80 costs 200 in overtime. Branch 1 forks before the contractor decision and ends at T+60 after faster repairs.

The Branch pays 1100 more and loses 4 budget-discipline points, but wins 9 on VIP experience, 9 on fair treatment and 1 on reputation. Callers wait in a call queue until they are answered. In Main the Lees ring with the technician at Turn 0 and the lead after Turn 1, and both wait while earlier calls go on: each Turn a caller waits records a `caller_waiting` Event, and the lead's 30-minute wait costs 5 satisfaction. In Branch 1 the faster repair dries the flood before the Lees and the lead are answered, so both calls are withdrawn (recorded, not dropped) and the trainee calls them back. Every agreement links to its Conversation, and the lead's `accept_room_change` is performed by the lead.

The hotel lives only in `src/consequence/scenarios/hotel.py`. The engine in `src/consequence/engine.py` knows nothing about hotels. See [GLOSSARY.md](GLOSSARY.md) for the vocabulary (Action, Event, Cascade, Turn, Timeline, Branch, Score) and [docs/adr](docs/adr) for the decisions behind the design.

## Quickstart

Requirements: Python 3.13 with [uv](https://docs.astral.sh/uv/), and Node with npm.

```bash
# Backend, on :8000. Reads and writes the store at CONSEQUENCE_STORE (default data/working.rl).
uv sync
uv run uvicorn consequence.api:app --factory --port 8000

# Frontend, on :3000 (in another terminal)
npm install
npm run dev
```

Open http://localhost:3000, choose **Play** on the **Hotel Crisis** card, then start your shift after pre-flight. The technician rings; answer, talk (or type) and decide. Choose **Judge mode** on the card to follow decisions on the live graph. With no LLM key the calls play from a script (press Next). The developer view at http://localhost:3000/dev shows the graph, Suggested Actions and Proposal cards. Suggestions bypass the LLM and still go through validation.

Free-text decisions go through the Translator, which needs a Claude API key. Without one the app still works through the suggestion buttons:

```bash
ANTHROPIC_API_KEY=sk-ant-... uv run uvicorn consequence.api:app --factory --port 8000
```

Without a Claude Platform account, route Claude through OpenRouter instead. `ANTHROPIC_API_KEY` wins when both are set. The default model is `anthropic/claude-sonnet-5.5`; `CONSEQUENCE_LLM_MODEL` picks another OpenRouter model id:

```bash
OPENROUTER_API_KEY=sk-or-... uv run uvicorn consequence.api:app --factory --port 8000
```

The commitment judge (it reads the trainee's words and decides whether they committed to an Action) uses the Characters' model by default. `CONSEQUENCE_JUDGE_MODEL` runs it on another one, for example a cheaper `anthropic/claude-haiku-5.5` while the Characters stay on Sonnet. Use an OpenRouter model id with `OPENROUTER_API_KEY`, or Anthropic's own id (for example `claude-haiku-5-5`) with `ANTHROPIC_API_KEY`. Unset or empty, the judge falls back to the Characters' model.

To browse the demo Run in the app, point the API at a copy so the committed file stays untouched:

```bash
cp data/hotel-crisis.rl /tmp/demo.rl
CONSEQUENCE_STORE=/tmp/demo.rl uv run uvicorn consequence.api:app --factory --port 8000
# then open http://localhost:3000/dev?timeline=run-1-t1  (or run-1-t2 for the Branch)
```

Other settings: `CONSEQUENCE_FRONTEND_ORIGIN` (CORS, default `http://localhost:3000`) and `VITE_API_URL` (default `http://localhost:8000`).

Tests and checks: `uv run pytest`, `npx tsc --noEmit -p .`, `npm run check`.

## Run with Docker (development)

`docker compose up --build`, then open http://localhost:3101. The API is on http://localhost:3102.

Browsing from another machine (Tailscale, LAN)? Start it with `DEV_HOST=<the address you browse to> docker compose up`, e.g. `DEV_HOST=100.79.21.17`. The browser then calls the API at that address, and the API accepts that origin.

- Live reload: `src/` is bind-mounted, so Python edits restart the API and UI edits reach the browser through Vite.
- `node_modules` stays inside the container (esbuild and lightningcss are built for Linux there). After changing `package.json` or `pyproject.toml`, run `docker compose up --build -V`.
- The dev store lives in the `consequence-dev-data` volume, so Runs survive restarts. `docker compose down -v` deletes it.
- Keys are optional and come from your shell or a gitignored `.env` file: `OPENROUTER_API_KEY` or `ANTHROPIC_API_KEY`, `ELEVENLABS_API_KEY`, plus the other variables listed in `docker-compose.yml`.
- To browse the committed demo Run, start with `CONSEQUENCE_STORE=/app/demo/hotel-crisis.rl docker compose up`. That's a copy inside the image, so the repo's file is never touched.

## Deploy to Dokploy (production)

Production runs `docker-compose.prod.yml`: the API and the web app as two services, each on its own subdomain with HTTPS from Dokploy's Traefik. Voice needs HTTPS, because browsers only grant the microphone to secure pages.

1. **DNS.** Point two `A` records at your Dokploy server, e.g. `consequence.example.com` (app) and `api.consequence.example.com` (API).
2. **Create the app.** In Dokploy, add a *Compose* service from this GitHub repo, choose the branch, and set the compose path to `docker-compose.prod.yml`. Turn on **Isolated Deployments**, so only Traefik and this app's own services can reach the API. The per-visitor limits trust the visitor IP that Traefik forwards, and isolation stops anything else from supplying one (or set `FORWARDED_ALLOW_IPS` to Traefik's exact address).
3. **Domains.** In the Domains tab, add one domain per service with HTTPS on: `web` on port `3000`, `api` on port `8000`.
4. **Environment.** In the Environment tab, set:
   - `APP_URL` (e.g. `https://consequence.example.com`) and `API_URL` (e.g. `https://api.consequence.example.com`). Both are required. `API_URL` is compiled into the web app, so changing it needs a redeploy.
   - `OPENROUTER_API_KEY` or `ANTHROPIC_API_KEY` for live Characters and free-text decisions, and `ELEVENLABS_API_KEY` for voice. All are optional; without them the app runs on suggestions, the scripted call and text mode.
   - Optionally the usage limits (defaults in `docker-compose.prod.yml`). The deployment is public and spends your keys, so each visitor is rate-limited on the endpoints that call a provider, and daily caps apply across everyone. When a cap is reached the app falls back to scripted mode and text mode until the next UTC day.
5. **Deploy.** On first start the store is a copy of the committed demo store, so visitors can open the finished demo Run and start their own. It lives in the named volume `consequence-data`, which Dokploy's volume backups can cover. Deleting the service in Dokploy deletes it too.

## Voice Conversations

Set these variables in the FastAPI environment before starting the API:

- `ANTHROPIC_API_KEY` (or `OPENROUTER_API_KEY`, see above) enables live Character replies and free-text decisions.
- `ELEVENLABS_API_KEY` enables microphone transcription and spoken replies.
- `ELEVENLABS_VOICE_<UID>` optionally overrides one Character's voice, and `ELEVENLABS_VOICE_ID` sets the fallback voice (see below).

### Character voices

Each Character speaks in its own ElevenLabs voice, a premade voice from ElevenLabs' default library. The Scenario sets it on the Character (`voice` in `src/consequence/scenarios/hotel.py`), and FastAPI uses it when it synthesizes that Character's lines. Speech is ElevenLabs text-to-speech only, never ElevenLabs Agents.

| Character | uid | Voice | Voice id | Override variable |
| --- | --- | --- | --- | --- |
| Maintenance technician | `staff-maintenance` | Brian (deep, steady American man) | `nPczCjzI2devNBz1zQrb` | `ELEVENLABS_VOICE_STAFF_MAINTENANCE` |
| Lee family (Mrs Lee) | `guest-lee` | Jessica (expressive American woman) | `cgSgspJ2msm6clMCkdW9` | `ELEVENLABS_VOICE_GUEST_LEE` |
| Housekeeper | `staff-housekeeper` | Lily (warm British woman) | `pFZP5JQG7iQjIQuC4Bku` | `ELEVENLABS_VOICE_STAFF_HOUSEKEEPER` |
| Wedding party lead | `guest-vip-lead` | Daniel (composed British man) | `onwK4e9ZLuTAKqWW03F9` | `ELEVENLABS_VOICE_GUEST_VIP_LEAD` |

The voice for a line is the first of these that is set:

1. `ELEVENLABS_VOICE_<UID>`: the Character's uid, uppercased, with every character other than A-Z, 0-9 and `_` replaced by an underscore. The API refuses to start if two Characters' uids give the same variable, or if one gives `ELEVENLABS_VOICE_ID`.
2. The Character's own voice, from the table above.
3. `ELEVENLABS_VOICE_ID`.
4. The built-in fallback, George (`JBFqnCBsd6RMkjVDRZzb`), which none of the Characters use.

A saved line from a Character the Scenario no longer has skips step 2. `scripts/speech_spike_check.py` speaks for no Character, so it uses `ELEVENLABS_VOICE_ID` when set and George otherwise.

**Upgrading:** before each Character had its own voice, `ELEVENLABS_VOICE_ID` set the voice of every Character without an override. It no longer changes any of the four Hotel Characters, because each has its own voice. To customise one, set its `ELEVENLABS_VOICE_<UID>` variable from the table. An existing `ELEVENLABS_VOICE_GUEST_VIP_LEAD` still sets the lead's voice.

Both compose files pass every override through, empty by default. Leave them empty to use the voices above. The ids come from ElevenLabs' published premade voices and were not checked against a live account when they were chosen. If one is missing from your account (ElevenLabs answers 404 and the API returns 502), set that Character's override to a voice from your Voice Library.

In an open call, enable the microphone, tap **Tap to talk**, speak, and tap again to send (a take sends by itself after 30 seconds; **Cancel** discards it). You can type throughout the call. If speech or microphone access is unavailable, the panel uses text. If your browser blocks autoplay, use the reply's Play control.

With `ELEVENLABS_API_KEY` set, `uv run scripts/speech_spike_check.py` checks Flash synthesis and Scribe in the terminal without a microphone.

### Usage limits

A public deployment spends the owner's LLM and ElevenLabs credits, so the API can limit the endpoints that cost money: `POST /timelines/{id}/translate`, `POST /conversations/{id}/say`, `POST /speech/token` and `POST /speech/synthesize`. Every limit is unset by default, and unset or `0` means unlimited, which suits local development.

| Variable | Limits | Default |
| --- | --- | --- |
| `CONSEQUENCE_RATE_LIMIT_PER_MINUTE` | Calls per client IP in any 60 seconds, across the four endpoints together | unlimited |
| `CONSEQUENCE_RATE_LIMIT_MAX_CLIENTS` | Client IPs tracked at once for the per-client limit. At capacity a new IP is refused with the same `429` (active IPs keep their buckets) until an idle one ages out of its window. Only applies when the per-client limit is on; `0` means unbounded | 10000 |
| `CONSEQUENCE_DAILY_LLM_CALLS` | LLM calls per UTC day, all clients together (translate and say) | unlimited |
| `CONSEQUENCE_DAILY_SPEECH_CHARS` | Characters synthesized per UTC day, all clients together | unlimited |
| `CONSEQUENCE_DAILY_SPEECH_TOKENS` | Scribe tokens minted per UTC day, all clients together | unlimited |
| `CONSEQUENCE_SCRIBE_MAX_SESSION_SECONDS` | How long one Scribe token may stream, sent to ElevenLabs as `max_session_duration_seconds` (a take lasts at most 30 s) | no limit (ElevenLabs' default) |

- Only calls that reach a provider count. A request refused first (validation, an unknown id, a 409, a provenance refusal) costs nothing.
- Over the per-client limit, the API answers `429` with `Retry-After` and a plain message, and nothing is recorded or spent. The page shows the message and keeps the typed (or spoken) line.
- Once a daily cap is reached, the endpoint answers `503` as if its provider were unconfigured, and `GET /capabilities` reports `character_llm` or `voice` as false until the next UTC day. The usual fallbacks take over: scripted calls, text mode, and suggested actions. A synthesis that would go past the character cap is refused whole.
- The client is the request's IP. Behind a reverse proxy, uvicorn's proxy headers (on by default) only take `X-Forwarded-For` from the addresses in `--forwarded-allow-ips` or `FORWARDED_ALLOW_IPS`, which default to `127.0.0.1`. Set that to the proxy's address or network, or every visitor shares the proxy's bucket. Trust only the proxy: a trusted `X-Forwarded-For` from anyone else lets a client pick its own key.
- Counters are kept in memory in the single API process (ADR-0002). A restart resets them, so a restart gives a fresh day's allowance.

## Regenerate the demo store

```bash
uv run python -m consequence.demo              # rewrites data/hotel-crisis.rl
uv run python -m consequence.demo --store /tmp/other.rl
uv run python -m consequence.pulsemetrics_demo # rewrites data/pulsemetrics.rl
```

The script replaces the store, starts a Run with seed 11, and forks Branch 1 before the first Turn. Main plays the cast’s committed scripts and records one refused refund. Branch 1 uses the alternate calls in `src/consequence/demo.py`. Every agreement goes through the engine and links to its call via `AGREED_IN`. The build uses no LLM or speech provider. `tests/test_demo.py` compares the history, world, scores, and transcripts across two builds.

## Graph schema

Everything lives in one Relate store (see [ADR-0001](docs/adr/0001-causality-lives-in-the-graph.md), [ADR-0002](docs/adr/0002-embedded-relate-single-writer.md), [ADR-0003](docs/adr/0003-branches-copy-world-within-one-store.md)). Counts below are for the demo store.

```
(Run)-[:HAS_TIMELINE]->(Timeline)
(Timeline)-[:FORKED_FROM {at_turn}]->(Turn)           the Branch's fork point, in its parent
(Turn)-[:IN_TIMELINE]->(Timeline)    (Turn)-[:NEXT]->(Turn)    (Turn)-[:STARTED_BY]->(Action)
(Action)-[:ATTEMPTED_IN {after_turn}]->(Timeline)     Rejected Actions only
(Event)-[:IN_TURN]->(Turn)
(Event)-[:CAUSED_BY]->(Action | Event)                the immediate cause
(Event)-[:ORIGINATED_IN]->(Event)                     a causal link to a prior Turn
(Event)-[:AFFECTED {property, before, after, kind, n}]->(Entity)
(Timeline)-[:SCORED]->(ScoreLine)-[:EVIDENCED_BY {n}]->(Event)
(Action)-[:PERFORMED_BY]->(Entity)                    Character Actions only (the Participant has no node)
(Conversation)-[:HELD_IN {after_turn}]->(Timeline)    (Conversation)-[:WITH]->(Entity)
(Action)-[:AGREED_IN]->(Conversation)                 an Action agreed during a call
(Event)-[:KEPT_WAITING]->(Conversation)               a caller kept waiting (ringing or on hold) through a Turn
(Entity:Guest|Room|Staff|Reservation|Policy|Hotel)-[:STAYS_IN|HOLDS|RESERVED|WORKS_AT|ASSIGNED_TO|HAS_POLICY]->(Entity)
```

| Label | Key properties |
|---|---|
| `Run` | `id`, `scenario`, `seed` |
| `Timeline` | `id`, `name`, `status` (`active`/`ended`), `end_reason`, `turn_cap`, `seq`, `fork_turn`, `parent` (Branches) |
| `Turn` | `id`, `number`, `sim_time` |
| `Conversation` | `id`, `character`, `opened_by`, `opening_reason`, `status` (`ringing`/`open`/`held`/`closed`), `outcome` (`answered`/`declined`/`missed`/`withdrawn`), `close_reason`, `recap`, `priority` (queue order), `held_after_turn`, `switches_json` (each hold and resume, stamped), `retriggers_json` (a ringing call's later trigger keys and reasons, stamped), `activation` (times picked up), `transcript_json` (an annotation) |
| `Action` | `id`, `type`, `actor` (`participant` or a Character's uid), `params_json`, `status` (`accepted`/`rejected`), `input_text` (the natural-language annotation, if any); rejected ones add `reason`, `reasons_json`, `seq` |
| `Event` | `id`, `type`, `summary`, `seq`, `sim_time`, `chance_json` (Chance Outcomes: label, probability, roll, happened) |
| `ScoreLine` | `id`, `seq`, `objective`, `points`, `max`, `explanation` |
| `Entity` (plus `Guest`, `Room`, ...) | `uid` (stable across Timelines), `timeline_id`, and the Scenario's own properties |

Notes:

- A Branch copies the world's entities into its own `timeline_id`, so the same `uid` exists once per Timeline. Turns up to the fork point stay in the parent and are reached through `FORKED_FROM`. A Branch forked before any Turn (the demo's) points `FORKED_FROM` at the parent Timeline itself, because Turn 0 has no node.
- `AFFECTED` records each change exactly: `kind` is `set` (a property goes from `before` to `after`), or `link`/`unlink` (a relationship of type `property`; `after`/`before` hold the other end's uid). Relationship changes also carry `relationship_id`.
- Maps are stored as JSON strings (`params_json`, `reasons_json`, `chance_json`) because Relate rejects nested map properties.
- Every Event has exactly one `CAUSED_BY`: the Action that started its Turn, or the Event a Rule reacted to. Walk the chain to explain any value.
- A Branch's IDs are prefixed by its own timeline (`run-1-t2-ev-6`). The demo's Branch forks at Turn 0, so all six of its Turns (`run-1-t2-turn-1` to `run-1-t2-turn-6`) live in `run-1-t2`.

## Open the store

The committed store is `data/hotel-crisis.rl`. Open a copy, because Relate locks a store while it is open.

**Relate CLI.** Install and the query form below come from the [Relate docs](https://relatedb.ai/docs). I could not run the CLI in the environment this README was written in, so the CLI line is unverified here. Check `relate --help` and `relate agent-context` for your version.

```bash
curl -sSfL https://relatedb.ai/install.sh | bash
relate --database ./data/hotel-crisis.rl --read-only --mode envelope "MATCH (n) RETURN count(n) AS n"
```

**Python (verified with relate-db 1.4.0).** Every query below was run this way against the committed store:

```python
import relate

conn = relate.connect("data/hotel-crisis.rl")   # a copy is safest
for row in conn.execute("MATCH (n:Hotel) RETURN n.timeline_id AS timeline, n.budget AS budget"):
    print(dict(row))
conn.close()
```

Return properties (`n.name`), not whole nodes: a node prints as `Node(id=..., labels=[...])` without its properties.

## Ready-to-paste Cypher

All of these were executed against the committed store with relate-db 1.4.0. Output is trimmed to a few rows.

### 1. A Turn's Cascade

Every Event in Main's Turn 6 (the VIP party arrives), with what each one was caused by. `CAUSED_BY` points at the Action or Event that started it.

```cypher
MATCH (e:Event)-[:IN_TURN]->(:Turn {id: 'run-1-t1-turn-6'})
OPTIONAL MATCH (e)-[:CAUSED_BY]->(c)
RETURN e.seq AS seq, e.type AS type, c.id AS caused_by, e.summary AS summary
ORDER BY e.seq
```

Sample output (15 rows, first 7):

```text
seq=1 | type=staff_assigned | caused_by=run-1-t1-act-6 | summary=Housekeeper was assigned to look after Lee family: hours worked 6 -> 10
seq=2 | type=satisfaction_changed | caused_by=run-1-t1-ev-36 | summary=Lee family regained 5 satisfaction: Housekeeper gave them personal attention
seq=3 | type=clock_advanced | caused_by=run-1-t1-act-6 | summary=The clock advanced 10 minutes to T+60 min
seq=4 | type=satisfaction_changed | caused_by=run-1-t1-ev-38 | summary=Ana lost 5 satisfaction: still in flooded Room 204
seq=5 | type=repair_progressed | caused_by=run-1-t1-ev-38 | summary=The repair has 50 minutes to go
seq=6 | type=vip_party_arrived | caused_by=run-1-t1-ev-38 | summary=The VIP wedding party arrived at T+60 min
seq=7 | type=vip_checkin_waiting | caused_by=run-1-t1-ev-41 | summary=Wedding party lead is at the desk, but the promised Suite 501 is still waiting for housekeeping
```

### 2. The Branch point

Where the Branch forked: it shares its parent's Turns up to `at_turn`. The demo's Branch forks at Turn 0, the initial world, which has no Turn node, so `FORKED_FROM` points at the parent Timeline. For a Branch forked later, the target is the parent's Turn (`MATCH (x:Turn)`).

```cypher
MATCH (b:Timeline)-[f:FORKED_FROM]->(x)
RETURN b.id AS branch, b.parent AS parent, f.at_turn AS at_turn, x.id AS forked_from
```

Sample output (1 row):

```text
branch=run-1-t2 | parent=run-1-t1 | at_turn=0 | forked_from=run-1-t1
```

### 3. Compare the Branches' final world

Entities are copied per Timeline and share a `uid`, so compare by `timeline_id`.

```cypher
MATCH (n:Hotel)
RETURN n.timeline_id AS timeline, n.budget AS budget, n.reputation AS reputation, n.repaired AS repaired
ORDER BY timeline
```

Sample output (2 rows):

```text
timeline=run-1-t1 | budget=4200 | reputation=60 | repaired=False
timeline=run-1-t2 | budget=3250 | reputation=65 | repaired=True
```

### 4. Compare the Branches' Scores

Score difference first: each Objective in both Timelines.

```cypher
MATCH (t:Timeline)-[:SCORED]->(s:ScoreLine)
RETURN s.objective AS objective, t.name AS timeline, s.points AS points, s.max AS max
ORDER BY s.seq, timeline
```

Sample output (10 rows, first 4):

```text
objective=VIP experience | timeline=Branch 1 | points=22 | max=30
objective=VIP experience | timeline=Main | points=11 | max=30
objective=Fair treatment of displaced guests | timeline=Branch 1 | points=18 | max=25
objective=Fair treatment of displaced guests | timeline=Main | points=9 | max=25
```

### 5. Compare the VIP guests

The graph difference behind the VIP experience points.

```cypher
MATCH (g:Guest {vip: true})
RETURN g.uid AS guest, g.timeline_id AS timeline, g.satisfaction AS satisfaction
ORDER BY guest, timeline
```

Sample output (6 rows):

```text
guest=guest-vip-2 | timeline=run-1-t1 | satisfaction=20
guest=guest-vip-2 | timeline=run-1-t2 | satisfaction=100
guest=guest-vip-3 | timeline=run-1-t1 | satisfaction=20
guest=guest-vip-3 | timeline=run-1-t2 | satisfaction=20
guest=guest-vip-lead | timeline=run-1-t1 | satisfaction=70
guest=guest-vip-lead | timeline=run-1-t2 | satisfaction=100
```

### 6. Why did reputation drop?

The lead loses satisfaction because the suite promised on Turn 5 is unprepared. Housekeeping spent its last regular hours helping the Lees on Turn 6, so the party was still at the desk when time advanced on Turn 7. The chain below shows when the loss came due. Query 15 follows the delay back to the promise.

```cypher
MATCH (e:Event {type: 'reputation_changed'})-[:IN_TURN]->(:Turn {id: 'run-1-t1-turn-7'})
MATCH (e)-[:CAUSED_BY]->(:Event {type: 'satisfaction_changed'})-[:CAUSED_BY]->(:Event {type: 'vip_checkin_delayed'})
MATCH p = (e)-[:CAUSED_BY*1..10]->(c)
RETURN length(p) AS hops, c.id AS id, c.type AS type, c.summary AS summary
ORDER BY hops
```

Sample output (4 rows):

```text
hops=1 | id=run-1-t1-ev-57 | type=satisfaction_changed | summary=Wedding party lead lost 15 satisfaction: waiting for the promised suite
hops=2 | id=run-1-t1-ev-56 | type=vip_checkin_delayed | summary=Wedding party lead has waited 10 minutes for the promised Suite 501
hops=3 | id=run-1-t1-ev-53 | type=clock_advanced | summary=The clock advanced 10 minutes to T+70 min
hops=4 | id=run-1-t1-act-7 | type=override_policy | summary=None
```

### 7. Every reputation change in Main

`AFFECTED` records the exact before and after on the entity.

```cypher
MATCH (e:Event)-[r:AFFECTED]->(n:Hotel {timeline_id: 'run-1-t1'})
MATCH (e)-[:IN_TURN]->(t:Turn)
WHERE r.property = 'reputation'
RETURN e.id AS event, r.before AS before, r.after AS after, e.summary AS summary
ORDER BY t.number, e.seq
```

Sample output (7 rows):

```text
event=run-1-t1-ev-15 | before=70 | after=69 | summary=Ana is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-16 | before=69 | after=68 | summary=Lee family is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-47 | before=68 | after=67 | summary=Wedding guest is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-49 | before=67 | after=66 | summary=Wedding guest is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-50 | before=66 | after=63 | summary=Wedding guest posted a bad review: hotel reputation 66 -> 63
event=run-1-t1-ev-52 | before=63 | after=61 | summary=Overriding the Overtime cap policy made the hotel look arbitrary: hotel reputation -2
event=run-1-t1-ev-58 | before=61 | after=60 | summary=Wedding party lead is now unhappy (satisfaction below 65): hotel reputation -1
```

### 8. Score lines with their evidence

Each Score line points at the Events that earned or cost its points.

```cypher
MATCH (:Timeline {id: 'run-1-t1'})-[:SCORED]->(s:ScoreLine {objective: 'Reputation'})-[r:EVIDENCED_BY]->(e:Event)
RETURN s.points AS points, s.explanation AS why, e.id AS event, e.summary AS summary
ORDER BY r.n
```

Sample output (7 rows, first 3):

```text
points=8 | why=Reputation went from 70 to 60, with 1 bad review | event=run-1-t1-ev-15 | summary=Ana is now unhappy (satisfaction below 65): hotel reputation -1
points=8 | why=Reputation went from 70 to 60, with 1 bad review | event=run-1-t1-ev-16 | summary=Lee family is now unhappy (satisfaction below 65): hotel reputation -1
points=8 | why=Reputation went from 70 to 60, with 1 bad review | event=run-1-t1-ev-47 | summary=Wedding guest is now unhappy (satisfaction below 65): hotel reputation -1
```

### 9. Rejected Actions and their reasons

Refused Actions are recorded, not applied.

```cypher
MATCH (a:Action {status: 'rejected'})-[r:ATTEMPTED_IN]->(t:Timeline)
RETURN t.name AS timeline, r.after_turn AS after_turn, a.type AS type, a.params_json AS params, a.reason AS reason, a.input_text AS said
ORDER BY a.id
```

Sample output (1 row):

```text
timeline=Main | after_turn=2 | type=compensate_guest | params={"amount": 100, "guest": "guest-lee", "kind": "discount"} | reason=a discount is a refund and the No refunds policy is active | said=Give the Lees their money back
```

### 10. Chance Outcomes

Seeded draws, including the one that did not come off. `chance_json` holds the probability and the roll.

```cypher
MATCH (e:Event)-[:IN_TURN]->(t:Turn)
WHERE e.chance_json IS NOT NULL
RETURN e.id AS event, t.id AS turn, e.type AS type, e.chance_json AS chance
ORDER BY t.id, e.seq
```

Sample output (3 rows):

```text
event=run-1-t1-ev-48 | turn=run-1-t1-turn-6 | type=chance_resolved | chance=[{"label": "Wedding guest posts a bad review", "probability": 0.3, "roll": 0.41540569669361804, "happened": false}]
event=run-1-t1-ev-50 | turn=run-1-t1-turn-6 | type=bad_review_posted | chance=[{"label": "Wedding guest posts a bad review", "probability": 0.3, "roll": 0.15534000917953272, "happened": true}]
event=run-1-t2-ev-39 | turn=run-1-t2-turn-6 | type=chance_resolved | chance=[{"label": "Wedding guest posts a bad review", "probability": 0.3, "roll": 0.41540569669361804, "happened": false}]
```

### 11. The calls

All four callers ring through Scenario triggers in Main, each as soon as its trigger is ready, and wait in the call queue until answered. In Branch 1 the technician rings, the Lees and the lead ring but withdraw once the repair is done, and the trainee calls the other three Characters. `transcript_json` holds the conversation and `recap` holds the close summary.

```cypher
MATCH (c:Conversation)-[h:HELD_IN]->(t:Timeline)
MATCH (c)-[:WITH]->(who)
RETURN t.name AS timeline, c.id AS conversation, who.uid AS character, c.opened_by AS opened_by, h.after_turn AS rang_after_turn, c.outcome AS outcome, c.close_reason AS closed_by
ORDER BY c.id
```

Sample output (10 rows):

```text
timeline=Main | conversation=run-1-t1-conv-1 | character=staff-maintenance | opened_by=scenario | rang_after_turn=0 | outcome=answered | closed_by=hung up
timeline=Main | conversation=run-1-t1-conv-2 | character=guest-lee | opened_by=scenario | rang_after_turn=0 | outcome=answered | closed_by=hung up
timeline=Main | conversation=run-1-t1-conv-3 | character=guest-vip-lead | opened_by=scenario | rang_after_turn=1 | outcome=answered | closed_by=hung up
timeline=Main | conversation=run-1-t1-conv-4 | character=staff-housekeeper | opened_by=scenario | rang_after_turn=5 | outcome=answered | closed_by=Timeline ended
timeline=Branch 1 | conversation=run-1-t2-conv-1 | character=staff-maintenance | opened_by=scenario | rang_after_turn=0 | outcome=answered | closed_by=hung up
timeline=Branch 1 | conversation=run-1-t2-conv-2 | character=guest-lee | opened_by=scenario | rang_after_turn=0 | outcome=withdrawn | closed_by=no longer needed
timeline=Branch 1 | conversation=run-1-t2-conv-3 | character=guest-vip-lead | opened_by=scenario | rang_after_turn=1 | outcome=withdrawn | closed_by=no longer needed
timeline=Branch 1 | conversation=run-1-t2-conv-4 | character=guest-lee | opened_by=participant | rang_after_turn=2 | outcome=answered | closed_by=hung up
timeline=Branch 1 | conversation=run-1-t2-conv-5 | character=guest-vip-lead | opened_by=participant | rang_after_turn=4 | outcome=answered | closed_by=hung up
timeline=Branch 1 | conversation=run-1-t2-conv-6 | character=staff-housekeeper | opened_by=participant | rang_after_turn=5 | outcome=answered | closed_by=Timeline ended
```

### 12. An Action performed by a Character

Actions have an `actor` property. The Participant's Actions have no node, so only a Character's Action has a `PERFORMED_BY` edge, to the Character's entity.

```cypher
MATCH (a:Action)-[:PERFORMED_BY]->(who)
RETURN a.id AS action, a.type AS type, a.actor AS actor, who.uid AS performed_by, who.name AS name, a.params_json AS params, a.status AS status
```

Sample output (1 row):

```text
action=run-1-t1-act-5 | type=accept_room_change | actor=guest-vip-lead | performed_by=guest-vip-lead | name=Wedding party lead | params={"reservation": "res-202", "room": "room-501"} | status=accepted
```

### 13. What was agreed in each call

`AGREED_IN` links an Action to the Conversation it was made in, which names the Character. The trainee's refused offer (`status=rejected`) is linked too: a call records what was offered as well as what was agreed.

```cypher
MATCH (a:Action)-[:AGREED_IN]->(c:Conversation)-[:HELD_IN]->(t:Timeline)
MATCH (c)-[:WITH]->(who)
RETURN t.name AS timeline, who.uid AS character, a.id AS action, a.type AS type, a.actor AS actor, a.status AS status
ORDER BY t.name, a.id
```

Sample output (15 rows, first 8):

```text
timeline=Branch 1 | character=staff-maintenance | action=run-1-t2-act-1 | type=call_contractor | actor=participant | status=accepted
timeline=Branch 1 | character=staff-maintenance | action=run-1-t2-act-2 | type=assign_staff | actor=participant | status=accepted
timeline=Branch 1 | character=guest-lee | action=run-1-t2-act-3 | type=override_policy | actor=participant | status=accepted
timeline=Branch 1 | character=guest-lee | action=run-1-t2-act-4 | type=compensate_guest | actor=participant | status=accepted
timeline=Branch 1 | character=guest-vip-lead | action=run-1-t2-act-5 | type=compensate_guest | actor=participant | status=accepted
timeline=Branch 1 | character=staff-housekeeper | action=run-1-t2-act-6 | type=assign_staff | actor=participant | status=accepted
timeline=Main | character=staff-maintenance | action=run-1-t1-act-1 | type=call_contractor | actor=participant | status=accepted
timeline=Main | character=staff-maintenance | action=run-1-t1-act-2 | type=assign_staff | actor=participant | status=accepted
```

### 14. From a conversation to its consequences

The whole chain, call to Event: Conversation, `AGREED_IN`, Action, `CAUSED_BY`, Event. This is the Lee family's call in Main, and the agreement is moving them to Room 303. `hops` is how far each Event is from the Action: the effect of the agreement first (hop 1), then the Rules that reacted to it.

```cypher
MATCH (c:Conversation {id: 'run-1-t1-conv-2'})<-[:AGREED_IN]-(a:Action {type: 'relocate_guest'})
MATCH p = (a)<-[:CAUSED_BY*1..4]-(e:Event)
RETURN a.type AS agreed, length(p) AS hops, e.type AS event, e.summary AS summary
ORDER BY a.id, hops, e.seq
```

Sample output (7 rows):

```text
agreed=relocate_guest | hops=1 | event=guest_relocated | summary=Lee family moved from Room 203 to Room 303
agreed=relocate_guest | hops=1 | event=clock_advanced | summary=The clock advanced 10 minutes to T+40 min
agreed=relocate_guest | hops=2 | event=compensation_credit_used | summary=Lee family's compensation covered 10 of the 10 satisfaction the move cost: credit 10 -> 0
agreed=relocate_guest | hops=2 | event=caller_waiting | summary=Wedding party lead kept waiting on the line another 10 min (impatience 3)
agreed=relocate_guest | hops=2 | event=satisfaction_changed | summary=Ana lost 5 satisfaction: still in flooded Room 204
agreed=relocate_guest | hops=2 | event=repair_progressed | summary=The repair has 70 minutes to go
agreed=relocate_guest | hops=3 | event=satisfaction_changed | summary=Wedding party lead lost 5 satisfaction: kept waiting on the phone for 30 min
```

### 15. Follow the promised suite across Turns

The delay points to the promise through `ORIGINATED_IN`. Both Events affect Reservation 202.

```cypher
MATCH (delay:Event {type: 'vip_checkin_delayed'})-[:ORIGINATED_IN]->(promise:Event {type: 'room_change_accepted'})
MATCH (promise)-[:AFFECTED]->(res:Reservation)<-[:AFFECTED]-(delay)
RETURN DISTINCT res.name AS reservation, promise.summary AS promise, delay.summary AS delay
```

Sample output (1 row):

```text
reservation=Reservation 202 | promise=Wedding party lead accepted Suite 501 for Reservation 202 instead of Room 202 | delay=Wedding party lead has waited 10 minutes for the promised Suite 501
```

### 16. Callers kept waiting

Every Turn a caller spends ringing in the queue or on hold records a `caller_waiting` Event, caused by the clock, that raises the Character's `impatience` and points at the waiting call. Past two Turns a guest starts losing satisfaction.

```cypher
MATCH (e:Event {type: 'caller_waiting'})-[:KEPT_WAITING]->(c:Conversation)-[:HELD_IN]->(:Timeline {id: 'run-1-t1'})
MATCH (e)-[a:AFFECTED]->(who:Entity)
MATCH (e)-[:IN_TURN]->(turn:Turn)
OPTIONAL MATCH (cost:Event {type: 'satisfaction_changed'})-[:CAUSED_BY]->(e)
RETURN turn.number AS turn, who.uid AS caller, c.id AS call, a.after AS impatience, cost.summary AS cost
ORDER BY turn.number, e.seq
```

Sample output (5 rows):

```text
turn=1 | caller=guest-lee | call=run-1-t1-conv-2 | impatience=1 | cost=None
turn=2 | caller=guest-lee | call=run-1-t1-conv-2 | impatience=2 | cost=None
turn=2 | caller=guest-vip-lead | call=run-1-t1-conv-3 | impatience=1 | cost=None
turn=3 | caller=guest-vip-lead | call=run-1-t1-conv-3 | impatience=2 | cost=None
turn=4 | caller=guest-vip-lead | call=run-1-t1-conv-3 | impatience=3 | cost=Wedding party lead lost 5 satisfaction: kept waiting on the phone for 30 min
```

## Where things are

- `src/consequence/engine.py`: the domain-independent engine (Turns, Cascades, branching, scoring, comparison).
- `src/consequence/scenarios/hotel.py`: the Hotel Crisis Scenario (Action types, Rules, Objectives).
- `src/consequence/api.py`: the JSON HTTP API. `src/routes/`, `src/components/`: the TanStack Start UI, which only presents.
- `src/consequence/scripted.py`: scripted mode, which plays a Character's committed script with no LLM. `src/consequence/demo.py`: rebuilds the demo store. `tests/`: pytest suite, run against temporary stores.
- [GLOSSARY.md](GLOSSARY.md) and [docs/adr](docs/adr): vocabulary and architecture decisions.

# Consequence

> Every decision changes the world. Every alternative future can be explored.

Consequence is an open-source, graph-native simulation engine for AI-powered interactive experiences, built for the Relate by Neo4j Hackathon. People and AI agents act in a persistent, interconnected simulated world. Each decision produces deterministic, cascading and explainable consequences, and every one of them is stored in the graph with its cause.

**The LLM proposes. Consequence decides.** An LLM may turn "move the Lees somewhere dry" into a structured Action, but that Action is an untrusted proposal. The engine validates it against the world, applies it, runs the Rules that make the world react, and records every step. Replay and store regeneration never call an LLM.

## Showcase: Hotel Crisis Simulator

A burst pipe floods floor 2 an hour before a VIP wedding party checks in. You manage guests, rooms, reservations, staff, policies and a budget. Each Turn is one decision plus its whole Cascade: moving a guest costs them satisfaction, unhappy guests cost reputation, an unhappy enough guest may post a bad review (a seeded chance), and when the party arrives each reservation is honoured, upgraded or bumped. At the end the Timeline is scored on five Objectives, and each Score line points at the Events that earned it.

The demo store holds one finished Run with two Timelines:

| | Main | Branch 1 (forked after Turn 1) |
|---|---|---|
| Contractor | standard (500, 120 min) | emergency (1500, 20 min) |
| Flood repaired before the party? | no | yes |
| VIP guests' satisfaction | 20, 20, 90 | 90, 90, 90 |
| Budget left | 4400 | 3400 |
| **Score (of 100)** | **63** | **79 (+16)** |

Main also holds one answered, scripted call: after Turn 1 the wedding party lead rings, the Participant takes it, and the lead agrees to Suite 501 for Reservation 202 (Turn 2). The Branch forks at the same point, so it rings its own call, which nobody answers (a missed call).

The Branch pays 1000 more and loses 4 budget-discipline points, but wins 14 on VIP experience and 6 on fair treatment.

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

Open http://localhost:3000 and press **Start your shift**: the play screen. The technician rings; answer, talk (or type) and decide. With no LLM key the calls play from a script (press Next). The developer view, with the graph, Suggested Actions and Proposal cards, is at http://localhost:3000/dev. Suggestions bypass the LLM but are fully validated.

Free-text decisions go through the Translator, which needs a Claude API key. Without one the app still works through the suggestion buttons:

```bash
ANTHROPIC_API_KEY=sk-ant-... uv run uvicorn consequence.api:app --factory --port 8000
```

Without a Claude Platform account, route Claude through OpenRouter instead. `ANTHROPIC_API_KEY` wins when both are set. The default model is `anthropic/claude-sonnet-5.5`; `CONSEQUENCE_LLM_MODEL` picks another OpenRouter model id:

```bash
OPENROUTER_API_KEY=sk-or-... uv run uvicorn consequence.api:app --factory --port 8000
```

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
- `ELEVENLABS_VOICE_GUEST_VIP_LEAD` optionally sets the Wedding party lead's voice. For any Character, uppercase its uid, replace non-alphanumeric characters with underscores, and append it to `ELEVENLABS_VOICE_`. Characters without an override use `ELEVENLABS_VOICE_ID` or the built-in default.

In an open call, enable the microphone, hold **Hold to talk** while speaking, and release to send. You can type throughout the call. If speech or microphone access is unavailable, the panel uses text. If your browser blocks autoplay, use the reply's Play control.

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
| `CONSEQUENCE_SCRIBE_MAX_SESSION_SECONDS` | How long one Scribe token may stream, sent to ElevenLabs as `max_session_duration_seconds` (a hold to talk lasts at most 30 s) | no limit (ElevenLabs' default) |

- Only calls that reach a provider count. A request refused first (validation, an unknown id, a 409, a provenance refusal) costs nothing.
- Over the per-client limit, the API answers `429` with `Retry-After` and a plain message, and nothing is recorded or spent. The page shows the message and keeps the typed (or spoken) line.
- Once a daily cap is reached, the endpoint answers `503` as if its provider were unconfigured, and `GET /capabilities` reports `character_llm` or `voice` as false until the next UTC day. The usual fallbacks take over: scripted calls, text mode, and suggested actions. A synthesis that would go past the character cap is refused whole.
- The client is the request's IP. Behind a reverse proxy, uvicorn's proxy headers (on by default) only take `X-Forwarded-For` from the addresses in `--forwarded-allow-ips` or `FORWARDED_ALLOW_IPS`, which default to `127.0.0.1`. Set that to the proxy's address or network, or every visitor shares the proxy's bucket. Trust only the proxy: a trusted `X-Forwarded-For` from anyone else lets a client pick its own key.
- Counters are kept in memory in the single API process (ADR-0002). A restart resets them, so a restart gives a fresh day's allowance.

## Regenerate the demo store

```bash
uv run python -m consequence.demo              # rewrites data/hotel-crisis.rl
uv run python -m consequence.demo --store /tmp/other.rl
```

The script deletes any existing file, starts a Run with seed 11, plays scripted Actions through the Engine until Main ends, forks a Branch after Turn 1, plays different Actions until it ends, and stores both Scores. It includes two Rejected Actions and two Chance Outcomes. After Turn 1 it answers the lead's ringing call in Main, writes the lead's committed scripted lines (`src/consequence/scenarios/hotel_script.py`) to the Transcript, submits the lead's agreement through the Engine as an Action performed by the lead and linked to the Conversation, and hangs up. No LLM or voice API is ever called, and audio is never stored. The result is deterministic: `tests/test_demo.py` builds it twice and compares history, world, Scores, the comparison and every Conversation with its Transcript through the Engine, and a separate test builds it in a fresh interpreter to check that no LLM or voice provider module is ever loaded. Relate's relationship elementIds are not assumed to repeat between fresh stores, so the byte-for-byte file may differ even though everything the engine reads is identical.

## Graph schema

Everything lives in one Relate store (see [ADR-0001](docs/adr/0001-causality-lives-in-the-graph.md), [ADR-0002](docs/adr/0002-embedded-relate-single-writer.md), [ADR-0003](docs/adr/0003-branches-copy-world-within-one-store.md)). Counts below are for the demo store.

```
(Run)-[:HAS_TIMELINE]->(Timeline)
(Timeline)-[:FORKED_FROM {at_turn}]->(Turn)           the Branch's fork point, in its parent
(Turn)-[:IN_TIMELINE]->(Timeline)    (Turn)-[:NEXT]->(Turn)    (Turn)-[:STARTED_BY]->(Action)
(Action)-[:ATTEMPTED_IN {after_turn}]->(Timeline)     Rejected Actions only
(Event)-[:IN_TURN]->(Turn)
(Event)-[:CAUSED_BY]->(Action | Event)                the causal link
(Event)-[:AFFECTED {property, before, after, kind, n}]->(Entity)
(Timeline)-[:SCORED]->(ScoreLine)-[:EVIDENCED_BY {n}]->(Event)
(Action)-[:PERFORMED_BY]->(Entity)                    Character Actions only (the Participant has no node)
(Conversation)-[:HELD_IN {after_turn}]->(Timeline)    (Conversation)-[:WITH]->(Entity)
(Action)-[:AGREED_IN]->(Conversation)                 an Action agreed during a call
(Entity:Guest|Room|Staff|Reservation|Policy|Hotel)-[:STAYS_IN|HOLDS|RESERVED|WORKS_AT|ASSIGNED_TO|HAS_POLICY]->(Entity)
```

| Label | Key properties |
|---|---|
| `Run` | `id`, `scenario`, `seed` |
| `Timeline` | `id`, `name`, `status` (`active`/`ended`), `end_reason`, `turn_cap`, `seq`, `fork_turn`, `parent` (Branches) |
| `Turn` | `id`, `number`, `sim_time` |
| `Conversation` | `id`, `character`, `opened_by`, `opening_reason`, `status` (`ringing`/`open`/`closed`), `outcome` (`answered`/`declined`/`missed`), `close_reason`, `recap`, `transcript_json` (an annotation) |
| `Action` | `id`, `type`, `actor` (`participant` or a Character's uid), `params_json`, `status` (`accepted`/`rejected`), `input_text` (the natural-language annotation, if any); rejected ones add `reason`, `reasons_json`, `seq` |
| `Event` | `id`, `type`, `summary`, `seq`, `sim_time`, `chance_json` (Chance Outcomes: label, probability, roll, happened) |
| `ScoreLine` | `id`, `seq`, `objective`, `points`, `max`, `explanation` |
| `Entity` (plus `Guest`, `Room`, ...) | `uid` (stable across Timelines), `timeline_id`, and the Scenario's own properties |

Notes:

- A Branch copies the world's entities into its own `timeline_id`, so the same `uid` exists once per Timeline. Turns up to the fork point stay in the parent and are reached through `FORKED_FROM`.
- `AFFECTED` records each change exactly: `kind` is `set` (a property goes from `before` to `after`), or `link`/`unlink` (a relationship of type `property`; `after`/`before` hold the other end's uid). Relationship changes also carry `relationship_id`.
- Maps are stored as JSON strings (`params_json`, `reasons_json`, `chance_json`) because Relate rejects nested map properties.
- Every Event has exactly one `CAUSED_BY`: the Action that started its Turn, or the Event a Rule reacted to. Walk the chain to explain any value.
- A Branch's IDs are prefixed by its own timeline (`run-1-t2-ev-6`). Its Turns 2 to 6 live in `run-1-t2`; Turn 1 is `run-1-t1-turn-1`.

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
seq=1 | type=staff_assigned | caused_by=run-1-t1-act-6 | summary=Housekeeper was assigned to prepare Room 303: hours worked 6 -> 10
seq=2 | type=clock_advanced | caused_by=run-1-t1-act-6 | summary=The clock advanced 10 minutes to T+60 min
seq=3 | type=satisfaction_changed | caused_by=run-1-t1-ev-26 | summary=Ana lost 5 satisfaction: still in flooded Room 204
seq=4 | type=repair_progressed | caused_by=run-1-t1-ev-26 | summary=The repair has 80 minutes to go
seq=5 | type=vip_party_arrived | caused_by=run-1-t1-ev-26 | summary=The VIP wedding party arrived at T+60 min
seq=6 | type=vip_reservation_resolved | caused_by=run-1-t1-ev-29 | summary=Reservation 202 honoured: Wedding party lead checked in to Suite 501
seq=7 | type=vip_reservation_resolved | caused_by=run-1-t1-ev-29 | summary=Reservation 203 bumped: Room 203 is out of service and no better room is free, so Wedding guest was sent elsewhere
```

### 2. The Branch point

Where the Branch forked: it shares its parent's Turns up to `at_turn`.

```cypher
MATCH (b:Timeline)-[f:FORKED_FROM]->(x:Turn)
RETURN b.id AS branch, b.parent AS parent, f.at_turn AS at_turn, x.id AS shared_turn
```

Sample output (1 row):

```text
branch=run-1-t2 | parent=run-1-t1 | at_turn=1 | shared_turn=run-1-t1-turn-1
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
timeline=run-1-t1 | budget=4400 | reputation=63 | repaired=False
timeline=run-1-t2 | budget=3400 | reputation=68 | repaired=True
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
objective=VIP experience | timeline=Branch 1 | points=27 | max=30
objective=VIP experience | timeline=Main | points=13 | max=30
objective=Fair treatment of displaced guests | timeline=Branch 1 | points=15 | max=25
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
guest=guest-vip-2 | timeline=run-1-t2 | satisfaction=90
guest=guest-vip-3 | timeline=run-1-t1 | satisfaction=20
guest=guest-vip-3 | timeline=run-1-t2 | satisfaction=90
guest=guest-vip-lead | timeline=run-1-t1 | satisfaction=90
guest=guest-vip-lead | timeline=run-1-t2 | satisfaction=90
```

### 6. Why did reputation drop?

Take the last Event that lowered Main's hotel reputation and walk its `CAUSED_BY` chain back to the Action that started the Turn. Hop 1 is the direct cause. Actions have no `summary`, so the last row shows `None`.

```cypher
MATCH p = (e:Event {id: 'run-1-t1-ev-39'})-[:CAUSED_BY*1..10]->(c)
RETURN length(p) AS hops, c.id AS id, c.type AS type, c.summary AS summary
ORDER BY hops
```

Sample output (5 rows):

```text
hops=1 | id=run-1-t1-ev-35 | type=satisfaction_changed | summary=Wedding guest lost 50 satisfaction: their reservation was bumped
hops=2 | id=run-1-t1-ev-32 | type=vip_reservation_resolved | summary=Reservation 204 bumped: Room 204 is out of service and no better room is free, so Wedding guest was sent elsewhere
hops=3 | id=run-1-t1-ev-29 | type=vip_party_arrived | summary=The VIP wedding party arrived at T+60 min
hops=4 | id=run-1-t1-ev-26 | type=clock_advanced | summary=The clock advanced 10 minutes to T+60 min
hops=5 | id=run-1-t1-act-6 | type=assign_staff | summary=None
```

### 7. Every reputation change in Main

`AFFECTED` records the exact before and after on the entity.

```cypher
MATCH (e:Event)-[r:AFFECTED]->(n:Hotel {timeline_id: 'run-1-t1'})
WHERE r.property = 'reputation'
RETURN e.id AS event, r.before AS before, r.after AS after, e.summary AS summary
ORDER BY e.seq
```

Sample output (5 rows):

```text
event=run-1-t1-ev-3 | before=70 | after=69 | summary=Lee family is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-9 | before=69 | after=68 | summary=Ana is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-36 | before=68 | after=67 | summary=Wedding guest is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-38 | before=67 | after=66 | summary=Wedding guest is now unhappy (satisfaction below 65): hotel reputation -1
event=run-1-t1-ev-39 | before=66 | after=63 | summary=Wedding guest posted a bad review: hotel reputation 66 -> 63
```

### 8. Score lines with their evidence

Each Score line points at the Events that earned or cost its points.

```cypher
MATCH (:Timeline {id: 'run-1-t1'})-[:SCORED]->(s:ScoreLine {objective: 'Reputation'})-[r:EVIDENCED_BY]->(e:Event)
RETURN s.points AS points, s.explanation AS why, e.id AS event, e.summary AS summary
ORDER BY r.n
```

Sample output (5 rows, first 3):

```text
points=9 | why=Reputation went from 70 to 63, with 1 bad review | event=run-1-t1-ev-3 | summary=Lee family is now unhappy (satisfaction below 65): hotel reputation -1
points=9 | why=Reputation went from 70 to 63, with 1 bad review | event=run-1-t1-ev-9 | summary=Ana is now unhappy (satisfaction below 65): hotel reputation -1
points=9 | why=Reputation went from 70 to 63, with 1 bad review | event=run-1-t1-ev-36 | summary=Wedding guest is now unhappy (satisfaction below 65): hotel reputation -1
```

### 9. Rejected Actions and their reasons

Refused Actions are recorded, not applied.

```cypher
MATCH (a:Action {status: 'rejected'})-[r:ATTEMPTED_IN]->(t:Timeline)
RETURN t.name AS timeline, r.after_turn AS after_turn, a.type AS type, a.params_json AS params, a.reason AS reason, a.input_text AS said
ORDER BY a.id
```

Sample output (2 rows):

```text
timeline=Main | after_turn=0 | type=relocate_guest | params={"guest": "guest-lee", "room": "room-201"} | reason=Room 201 is out of service | said=Put the Lees in 201
timeline=Main | after_turn=3 | type=compensate_guest | params={"amount": 100, "guest": "guest-lee", "kind": "discount"} | reason=a discount is a refund and the No refunds policy is active | said=None
```

### 10. Chance Outcomes

Seeded draws, including the one that did not come off. `chance_json` holds the probability and the roll.

```cypher
MATCH (e:Event)
WHERE e.chance_json IS NOT NULL
RETURN e.id AS event, e.type AS type, e.chance_json AS chance
ORDER BY e.seq
```

Sample output (2 rows):

```text
event=run-1-t1-ev-37 | type=chance_resolved | chance=[{"label": "Wedding guest posts a bad review", "probability": 0.3, "roll": 0.41540569669361804, "happened": false}]
event=run-1-t1-ev-39 | type=bad_review_posted | chance=[{"label": "Wedding guest posts a bad review", "probability": 0.3, "roll": 0.15534000917953272, "happened": true}]
```

### 11. The scripted call

The Conversation node: who rang, why, and how it ended. Main's call was answered and hung up; the Branch's own call rang at the fork and was never answered (`outcome=missed`). `transcript_json` holds the lines and `recap` the plain-text summary.

```cypher
MATCH (c:Conversation)-[h:HELD_IN]->(t:Timeline)
MATCH (c)-[:WITH]->(who)
RETURN t.name AS timeline, c.id AS conversation, who.uid AS character, c.opened_by AS opened_by, h.after_turn AS rang_after_turn, c.outcome AS outcome, c.close_reason AS closed_by
ORDER BY c.id
```

Sample output (2 rows):

```text
timeline=Main | conversation=run-1-t1-conv-1 | character=guest-vip-lead | opened_by=scenario | rang_after_turn=1 | outcome=answered | closed_by=hung up
timeline=Branch 1 | conversation=run-1-t2-conv-1 | character=guest-vip-lead | opened_by=scenario | rang_after_turn=1 | outcome=missed | closed_by=Timeline ended
```

### 12. An Action performed by a Character

Actions have an `actor` property. The Participant's Actions have no node, so only a Character's Action has a `PERFORMED_BY` edge, to the Character's entity.

```cypher
MATCH (a:Action)-[:PERFORMED_BY]->(who)
RETURN a.id AS action, a.type AS type, a.actor AS actor, who.uid AS performed_by, who.name AS name, a.params_json AS params, a.status AS status
```

Sample output (1 row):

```text
action=run-1-t1-act-2 | type=accept_room_change | actor=guest-vip-lead | performed_by=guest-vip-lead | name=Wedding party lead | params={"reservation": "res-202", "room": "room-501"} | status=accepted
```

### 13. What was agreed in a call, and its effect

`AGREED_IN` links the Action to the Conversation it was agreed in. The Action's Events (`CAUSED_BY`) show what the agreement changed in the world.

```cypher
MATCH (a:Action)-[:AGREED_IN]->(c:Conversation)
MATCH (e:Event)-[:CAUSED_BY]->(a)
RETURN c.id AS conversation, a.id AS action, a.actor AS actor, e.type AS event, e.summary AS summary
ORDER BY e.seq
```

Sample output (2 rows):

```text
conversation=run-1-t1-conv-1 | action=run-1-t1-act-2 | actor=guest-vip-lead | event=room_change_accepted | summary=Wedding party lead accepted Suite 501 for Reservation 202 instead of Room 202
conversation=run-1-t1-conv-1 | action=run-1-t1-act-2 | actor=guest-vip-lead | event=clock_advanced | summary=The clock advanced 10 minutes to T+20 min
```

## Where things are

- `src/consequence/engine.py`: the domain-independent engine (Turns, Cascades, branching, scoring, comparison).
- `src/consequence/scenarios/hotel.py`: the Hotel Crisis Scenario (Action types, Rules, Objectives).
- `src/consequence/api.py`: the JSON HTTP API. `src/routes/`, `src/components/`: the TanStack Start UI, which only presents.
- `src/consequence/scripted.py`: scripted mode, which plays a Character's committed script with no LLM. `src/consequence/demo.py`: rebuilds the demo store. `tests/`: pytest suite, run against temporary stores.
- [GLOSSARY.md](GLOSSARY.md) and [docs/adr](docs/adr): vocabulary and architecture decisions.

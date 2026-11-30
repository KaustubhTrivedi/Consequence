# Consequence

Consequence is an open-source, graph-native simulation engine for AI-powered interactive experiences. It is being built for the Relate by Neo4j Hackathon.

> Every decision changes the world. Every alternative future can be explored.

Users and AI agents interact with persistent, interconnected simulated worlds. Their decisions produce deterministic, cascading and explainable consequences.

**Core principle: the LLM proposes actions. Consequence determines what happens.**

## Product direction

These are intended capabilities, not finalized requirements. Requirements are still being worked out in discovery sessions. Don't turn any item into a spec, issue or implementation plan unless the user asks you to.

- Persistent graph-based world state
- Deterministic action validation and execution
- Cascading consequences across connected entities
- Multiple AI-powered characters operating within a shared world
- Causal explanations and event history
- Simulation replay and state restoration
- Branchable timelines and counterfactual exploration
- Comparison of alternative outcomes
- Extensible, domain-independent scenario definitions

The first showcase is a **Hotel Crisis Simulator**. Users make operational decisions involving guests, employees, rooms, reservations, policies and budgets. It demonstrates the engine but is not the product, so hotel concepts must stay out of the engine core.

## Decisions

Agreed:

- Frontend: TanStack Start, React, TypeScript (initialized)
- Backend: Python and FastAPI, with dependencies managed by uv (initialized)
- Graph database: Relate by Neo4j
- Issue tracking and execution management: Beads
- LLM integration: provider-agnostic

Every other architectural and technology choice is still open. Examples: how responsibilities split between Python and TypeScript, the graph model, how events and timelines are stored, the frontend/backend API, and which LLM providers come first.

When the user agrees a decision, add it to the list above. Until then, present it as a proposal or assumption.

## Engineering principles

- Relate is fundamental to the simulation. Don't reduce it to a storage or retrieval layer.
- Keep simulation logic, persistence, conversational intelligence and presentation separate.
- Treat LLM-generated actions as untrusted proposals. They must pass validation before they can change world state.
- Prefer deterministic, reproducible and testable behaviour.
- Make every consequence and state transition traceable to its cause.
- Verify dependencies and database capabilities before relying on them. Don't assume that a Neo4j feature, query construct or driver behaviour also works in Relate. Check Relate's docs or a running instance first.
- Avoid premature abstractions, unnecessary dependencies and overengineering.
- Deliver working vertical slices rather than large, speculative implementations.

## Workflow

- Inspect existing code and docs before proposing changes.
- Don't make significant product or architectural decisions silently. Name the choice, recommend an option and let the user decide.
- In plans, issues and reviews, label each point as an agreed decision, a proposal or an assumption.
- Matt Pocock's skills are used for requirements discovery, architecture discussions, planning and implementation. Invoke a skill only when the user explicitly requests it. A skill whose description happens to match the task does not count as a request.
- Don't preempt future `/grill-me` sessions. If a task depends on an unresolved requirement, flag it and leave the answer to the user.
- Use test-driven development where appropriate. No test runner is configured yet, and choosing one is an open decision.

## Issue tracking (Beads)

Beads (`bd`) is the source of truth for actionable work, issues, dependencies, blockers and implementation progress. Run `bd prime` at the start of a session and after context compaction to get the installed version's workflow. Command conventions are in `docs/agents/issue-tracker.md`.

- Consult Beads before starting implementation (`bd ready`, `bd show <id>`).
- Tie implementation work to its issue. Claim the issue (`bd update <id> --claim`) and reference its ID in related commits.
- Record newly discovered work and blockers as issues with dependencies. Run `bd search` first so you don't create duplicates.
- Keep statuses and dependencies accurate as work moves. Close issues with a reason.
- Don't track tasks or backlogs in Markdown files or any other parallel system.

## Repository

- `src/routes/`: TanStack Start file-based routes. `src/consequence/`: Python package (currently a stub).
- JavaScript uses npm (`package-lock.json`). Run `npm run dev` for the dev server on port 3000 and `npm run check` for Biome lint and format checks.
- Python 3.13 runs through uv. Use `uv run <command>`.

## Agent skills

### Issue tracker

Issues are tracked in beads (`bd` CLI, local `.beads/` database). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Matt Pocock skills

Installed in `~/.agents/skills/`. `/ask-matt` routes between them. The "Workflow" rule applies: invoke one only when the user asks, even if its description matches the task. `/setup-matt-pocock-skills` has already been run for this repo.

- **Discovery and planning:** `/grill-with-docs` (interview, writes `GLOSSARY.md` and ADRs; preferred in this repo), `/grill-me` (stateless interview), `/grilling` (the interview primitive), `/wayfinder` (map decision tickets for work too big for one session), `/prototype`, `/research`, `/to-questionnaire`
- **Spec to ship:** `/to-spec`, `/to-tickets`, `/implement`, `/implement-spec`, `/tdd`, `/code-review`, `/pr`
- **Issues and bugs:** `/triage`, `/diagnosing-bugs`
- **Architecture and domain:** `/improve-codebase-architecture`, `/codebase-design`, `/domain-modeling`
- **Session and meta:** `/handoff`, `/retro`, `/wait-what`, `/teach`, `/wizard`, `/writing-for-agents`, `/git-guardrails-claude-code`

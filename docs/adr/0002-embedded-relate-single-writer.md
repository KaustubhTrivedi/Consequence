# Embedded Relate with a single writer

Status: accepted (2026-11-30)

## Context

Relate (`relate-db` 1.4.0) is an embedded graph database. It can also be served over Bolt or HTTP with `relate serve`. A store accepts only one writer process, and a Python connection is bound to the thread that opened it. The hackathon requires the graph to persist, so judges can inspect it.

## Decision

The FastAPI process opens a single-file `.rl` store with `relate.connect(path)` and is its only writer. All database work runs on one dedicated thread. The frontend reaches the graph only through FastAPI. The demo store is committed to the repo.

We verified on 2026-11-30 that `relate-db` 1.4.0 writes one self-contained `.rl` file, which a fresh process reads back after reopening.

## Consequences

- There is no separate database process to run, which matches how Relate is designed to be used.
- Writes are serialized, which suits a deterministic, turn-based engine.
- Judges can't attach Neo4j tools while the app is running. They can inspect the committed store with the `relate` CLI, or through `relate serve` when the app isn't running.

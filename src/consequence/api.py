"""JSON HTTP API: thin adapters over the Engine. One store and one Scenario per process.

Handlers are sync on purpose: GraphStore blocks, so FastAPI runs them in its
thread pool instead of on the event loop.
"""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from os import PathLike

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from consequence.engine import Engine, RunStarted, UnknownTimeline, WorldView
from consequence.graph_store import GraphStore
from consequence.scenarios.hotel import HOTEL

DEFAULT_STORE = "data/working.rl"
DEFAULT_FRONTEND_ORIGIN = "http://localhost:3000"


class StartRun(BaseModel):
    seed: int = 1


def create_app(
    store_path: str | PathLike[str], frontend_origin: str = DEFAULT_FRONTEND_ORIGIN
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store = GraphStore(store_path)
        app.state.engine = Engine(store, HOTEL)
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="Consequence", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[frontend_origin],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def engine(request: Request) -> Engine:
        return request.app.state.engine

    @app.post("/runs", status_code=201)
    def start_run(body: StartRun, request: Request) -> RunStarted:
        return engine(request).start_run(seed=body.seed)

    @app.get("/timelines/{timeline_id}/world")
    def world(timeline_id: str, request: Request) -> WorldView:
        try:
            return engine(request).world_view(timeline_id)
        except UnknownTimeline as err:
            raise HTTPException(404, f"unknown timeline {timeline_id}") from err

    return app


def app() -> FastAPI:
    """Factory for `uvicorn --factory`, configured by CONSEQUENCE_STORE and CONSEQUENCE_FRONTEND_ORIGIN."""
    return create_app(
        os.environ.get("CONSEQUENCE_STORE", DEFAULT_STORE),
        os.environ.get("CONSEQUENCE_FRONTEND_ORIGIN", DEFAULT_FRONTEND_ORIGIN),
    )

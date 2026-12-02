"""Proposals offered in each Conversation, held by the API in memory only (AGENTS.md, Voice layer, Provenance).

A Proposal the Character service offers (or, in scripted mode, one the server offers from a script) is
registered here. A submit linked to a Conversation must match one exactly, by type, params after validation
and actor, or the API refuses it before the engine sees it. Offers are never written to the graph: they go
when a new line is said, when the call closes, once used, and with the process, so after a restart a
Proposal must be offered again.
"""

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import ValidationError

from consequence.engine import (
    ConversationClosed,
    ConversationMismatch,
    TimelineEnded,
    UnknownConversation,
    UnknownTimeline,
)
from consequence.scenario import Scenario

T = TypeVar("T")

# The refusals the engine makes before it records anything, so a submit that raises one left no trace and its
# offer can stand. Any other failure may have come after the Turn committed (for example while updating the
# call's agreements), so the offer is used up: a retry could otherwise record the same agreement twice.
REFUSED_BEFORE_RECORDING: tuple[type[Exception], ...] = (
    UnknownTimeline,
    TimelineEnded,
    ConversationClosed,
    ConversationMismatch,
    UnknownConversation,
)


@dataclass(frozen=True)
class Offer:
    """An Action offered for the Participant to confirm: `actor` would perform it."""

    type: str
    params: dict[str, Any]
    actor: str

    def _key(self) -> tuple[str, str, str]:
        return self.type, json.dumps(self.params, sort_keys=True), self.actor


class NotOffered(LookupError):
    """The submit matches no Proposal offered in its Conversation."""


def normalised(scenario: Scenario, action_type: str, params: dict[str, Any], actor: str) -> Offer | None:
    """The submit as an Offer, with params as the Action type's model reads them, or None if they can't be read."""
    kind = next((a for a in scenario.action_types if a.name == action_type), None)
    if kind is None:
        return None
    try:
        return Offer(action_type, kind.params.model_validate(params).model_dump(mode="json"), actor)
    except ValidationError:
        return None


class ProposalOffers:
    """The open Proposals per Conversation. Thread-safe: the API's handlers run in a thread pool."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Conversation id -> (its Timeline id, its offers in the order they were made).
        self._offers: dict[str, tuple[str, list[Offer]]] = {}
        # Conversation id -> the newest generation (Transcript length after an exchange) a replacement came
        # from, so a reply landing late can't overwrite the offers of a later exchange.
        self._generations: dict[str, int] = {}

    def offer(self, conversation_id: str, timeline_id: str, offer: Offer) -> None:
        """Offer `offer` in the Conversation, alongside any it already has."""
        with self._lock:
            _, offers = self._offers.setdefault(conversation_id, (timeline_id, []))
            if offer._key() not in {o._key() for o in offers}:
                offers.append(offer)

    def offered(self, conversation_id: str) -> list[Offer]:
        with self._lock:
            return list(self._offers.get(conversation_id, ("", []))[1])

    def replace(
        self, conversation_id: str, timeline_id: str, offers: list[Offer], generation: int | None = None
    ) -> None:
        """A new line was said: the Conversation's earlier offers go, and `offers` (perhaps none) stand instead.

        `generation` orders replacements from concurrent handlers: pass the Transcript length after the
        exchange, and a replacement older than one already applied is ignored. Without it, it always applies.
        """
        with self._lock:
            if generation is not None:
                if generation < self._generations.get(conversation_id, 0):
                    return
                self._generations[conversation_id] = generation
            self._offers.pop(conversation_id, None)
            if offers:
                self._offers[conversation_id] = (timeline_id, list(offers))

    def drop(self, conversation_id: str) -> None:
        """Forget the Conversation's offers: a new line was said, or the call closed."""
        with self._lock:
            self._offers.pop(conversation_id, None)

    def drop_timeline(self, timeline_id: str) -> None:
        """Forget the offers of every Conversation in the Timeline: it has ended, and its call with it."""
        with self._lock:
            for conversation_id in [c for c, (t, _) in self._offers.items() if t == timeline_id]:
                del self._offers[conversation_id]

    def redeem(
        self,
        conversation_id: str,
        offer: Offer | None,
        submit: Callable[[], T],
        keep_on: tuple[type[Exception], ...] = REFUSED_BEFORE_RECORDING,
    ) -> T:
        """Run `submit` if `offer` was offered in the Conversation, and use the offer up once it has run.

        Raises NotOffered otherwise. The offer stands only if `submit` raises one of `keep_on`, the refusals
        made before anything is recorded; it is used up on a result (accepted or rejected) and on any other
        exception, since the Turn may already have committed.
        Redeeming holds the lock throughout, so one offer can't be submitted twice at once. The lock is not
        reentrant: `submit` must not call back into this ProposalOffers, or it would deadlock.
        """
        with self._lock:
            offers = self._offers.get(conversation_id, ("", []))[1]
            match = next((o for o in offers if offer is not None and o._key() == offer._key()), None)
            if match is None:
                raise NotOffered(conversation_id)
            try:
                result = submit()
            except keep_on:
                raise
            except BaseException:
                offers.remove(match)
                raise
            offers.remove(match)
            return result

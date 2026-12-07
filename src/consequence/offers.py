"""Proposals offered in each Conversation, held by the API in memory only (AGENTS.md, Voice layer, Provenance).

A Proposal the Character service offers (or, in scripted mode, one the server offers from a script) is
published here. A submit linked to a Conversation must match one exactly, by type, params after validation
and actor, or the API refuses it before the engine sees it. Offers are never written to the graph: they go
when a new line is said, when the call closes, once used, and with the process, so after a restart a
Proposal must be offered again.

Every exchange commits its Transcript lines first and publishes its offers afterwards (with no lock held
across the LLM call before it). What keeps that safe:

- Generation: the Transcript length the exchange's own append left. A publication older than one already
  made is ignored. A redeemed offer carries its generation into the engine, which refuses it inside the
  Turn's transaction if the Transcript has grown since, so an offer can't be confirmed once a newer line is
  in, even one whose offers aren't published yet.
- Offer id: each published offer gets a fresh id, which the confirming submit must name. A card from an
  earlier exchange can't redeem an identical offer made later, whose generation is newer.
- Closure: the API publishes from a job on the graph writer that first checks the call is still open
  (`Engine.while_open`), so a publication is ordered after every close that has committed, whatever its
  route, and none lands on a closed call. The same job also checks the Transcript hasn't grown past the
  exchange's generation, so a reply a newer exchange has overtaken returns no card at all (not one that
  could only be refused on confirm). Retiring afterwards forgets what was left.

Lock order: this object's lock is a leaf. Nothing is called while it is held but this object's own
dictionary work: never the engine, the store or another lock. So taking it on the graph writer (as a
publication does) can't deadlock: no thread holding it ever waits for the writer.
"""

import json
import threading
import uuid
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


@dataclass
class _Published:
    """A Conversation's offers, and the generation of the exchange that published them."""

    timeline_id: str
    generation: int
    # Offer id -> the offer, in the order they were made.
    offers: dict[str, Offer]
    # A follow-up attached to one of these offers (offer id, data): it stands only while that offer does.
    follow_up: tuple[str, Any] | None = None


class ProposalOffers:
    """The open Proposals per Conversation. Thread-safe: the API's handlers run in a thread pool."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Conversation id -> its latest publication. An entry stays, perhaps with no offers, so that an older
        # publication arriving late can be told apart.
        self._published: dict[str, _Published] = {}
        # Calls that closed and Timelines that ended: nothing more is published for them. One short id per
        # call or Timeline for the life of the process.
        self._retired: set[str] = set()
        self._ended: set[str] = set()

    def publish(
        self, conversation_id: str, timeline_id: str, offers: list[Offer], generation: int,
        replacing: str | None = None,
    ) -> list[str] | None:
        """An exchange was saved: the Conversation's earlier offers go, and `offers` (perhaps none) stand instead.

        `generation` is the Transcript length the exchange's own append left. Returns each offer's new id, in
        order. Returns None, changing nothing, if a publication from a later exchange has already been made or
        the call or its Timeline has been retired: then `offers` were never offered.
        With `replacing` (an offer id), the publication is made only while that offer is still offered, checked
        under the same lock, so an offer confirmed meanwhile can't be offered again: otherwise NotOffered.
        """
        with self._lock:
            if conversation_id in self._retired or timeline_id in self._ended:
                return None
            current = self._published.get(conversation_id)
            if replacing is not None and (current is None or replacing not in current.offers):
                raise NotOffered(conversation_id)
            if current is not None and generation < current.generation:
                return None
            ids = [uuid.uuid4().hex for _ in offers]
            self._published[conversation_id] = _Published(timeline_id, generation, dict(zip(ids, offers, strict=True)))
            return ids

    def offered(self, conversation_id: str) -> list[Offer]:
        with self._lock:
            current = self._published.get(conversation_id)
            return list(current.offers.values()) if current else []

    def offer_ids(self, conversation_id: str) -> list[str]:
        with self._lock:
            current = self._published.get(conversation_id)
            return list(current.offers) if current else []

    def attach(self, conversation_id: str, offer_id: str, generation: int, data: Any) -> bool:
        """Attach `data` to the offer `offer_id`, if it is still offered in the publication made at `generation`.

        Returns whether it was attached. It goes whenever the offer does: used, replaced by a newer publication,
        or retired with the call or its Timeline. Callers order it after closes as for a publication
        (`Engine.while_open`)."""
        with self._lock:
            current = self._published.get(conversation_id)
            if current is None or current.generation != generation or offer_id not in current.offers:
                return False
            current.follow_up = (offer_id, data)
            return True

    def attached(self, conversation_id: str) -> Any:
        """What is attached to a still-offered offer in the Conversation, or None."""
        with self._lock:
            current = self._published.get(conversation_id)
            if current is None or current.follow_up is None or current.follow_up[0] not in current.offers:
                return None
            return current.follow_up[1]

    def retire(self, conversation_id: str) -> None:
        """The call is over: forget its offers, and refuse any publication that lands late."""
        with self._lock:
            self._published.pop(conversation_id, None)
            self._retired.add(conversation_id)

    def retire_timeline(self, timeline_id: str) -> None:
        """The Timeline has ended, and its call with it: retire every Conversation in it."""
        with self._lock:
            self._ended.add(timeline_id)
            for conversation_id in [c for c, p in self._published.items() if p.timeline_id == timeline_id]:
                del self._published[conversation_id]
                self._retired.add(conversation_id)

    def redeem(
        self,
        conversation_id: str,
        offer_id: str | None,
        offer: Offer | None,
        submit: Callable[[int], T],
        keep_on: tuple[type[Exception], ...] = REFUSED_BEFORE_RECORDING,
    ) -> T:
        """Run `submit(generation)` if `offer` is offered in the Conversation as `offer_id`, using the offer up.

        Raises NotOffered otherwise: an id from an earlier publication is refused even if the same offer was
        made again since. `submit` gets the generation the offer was published at and must have
        the engine refuse it if the Transcript has grown since (see `Engine.submit`'s `agreed_at`).
        The offer is taken before `submit` runs, so a second confirmation of it meanwhile is NotOffered,
        and no lock is held while the engine works. It is put back only if `submit` raises one of `keep_on`,
        the refusals made before anything is recorded, and no newer publication or retirement has happened
        since. It stays used on a result (accepted or rejected) and on any other exception, since the Turn
        may already have committed.

        `keep_on` reads "nothing was recorded" from the exception's type. Having the engine report whether
        its recording committed would be more direct; it is left as is (an optional nit in vxa.18) because
        every refusal it lists is raised in the Turn's transaction before anything is written.
        """
        with self._lock:
            current = self._published.get(conversation_id)
            taken = current.offers.get(offer_id) if current is not None and offer_id is not None else None
            if current is None or taken is None or offer is None or taken._key() != offer._key():
                raise NotOffered(conversation_id)
            del current.offers[offer_id]
        try:
            return submit(current.generation)
        except keep_on:
            with self._lock:
                if self._published.get(conversation_id) is current and conversation_id not in self._retired:
                    current.offers[offer_id] = taken
            raise

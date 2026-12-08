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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from consequence.scenario import Scenario

_IN_FLIGHT = "This offer is being redeemed."
_REDEEMED = "This offer has already been redeemed."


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


class OfferConflict(Exception):
    """Another submission has reserved or redeemed this offer."""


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

    reserved: set[str] = field(default_factory=set)
    # Keep redeemed ids across publications until the call retires.
    redeemed: dict[str, Offer] = field(default_factory=dict)
    # A direct commitment's publication is provisional until its Turn records an outcome. It keeps the last valid
    # publication before it (never another provisional one), to put back if its Turn records nothing.
    provisional: bool = False
    previous: "_Published | None" = None


@dataclass
class _Reservation:
    generation: int
    recorded: bool = False

    def commit(self) -> None:
        self.recorded = True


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
        *, observed_ids: list[str] | None = None, same_exchange: bool = False,
    ) -> list[str] | None:
        """An exchange was saved: the Conversation's earlier offers go, and `offers` (perhaps none) stand instead.

        `generation` is the Transcript length the exchange's own append left. Returns each offer's new id, in
        order. Returns None, changing nothing, if a publication from a later exchange has already been made or
        the call or its Timeline has been retired: then `offers` were never offered.
        With `replacing` (an offer id), the publication is made only while that offer is still offered, checked
        under the same lock, so an offer confirmed meanwhile can't be offered again: otherwise NotOffered.
        With `observed_ids`, a direct commitment can replace the current publication only if it holds no
        reservation and none of the offers seen in the exchange's snapshot were redeemed meanwhile.
        With `same_exchange`, publishing the same offers at the same generation again (a scripted exchange's offer,
        published by its own request and offered again on resume) returns the ids already published: one offer per
        exchange, never a second id for the same agreement.
        """
        with self._lock:
            if conversation_id in self._retired or timeline_id in self._ended:
                return None
            current = self._published.get(conversation_id)
            if replacing is not None and (current is None or replacing not in current.offers):
                raise NotOffered(conversation_id)
            if current is not None and generation < current.generation:
                return None
            if observed_ids is not None and current is not None:
                if current.reserved:
                    raise OfferConflict(_IN_FLIGHT)
                if not current.redeemed.keys().isdisjoint(observed_ids):
                    raise OfferConflict(_REDEEMED)
            if (
                same_exchange and current is not None and current.generation == generation
                and [o._key() for o in current.offers.values()] == [o._key() for o in offers]
            ):
                return list(current.offers)
            ids = [uuid.uuid4().hex for _ in offers]
            self._published[conversation_id] = _Published(
                timeline_id, generation, dict(zip(ids, offers, strict=True)),
                redeemed=current.redeemed if current is not None else {},
                provisional=observed_ids is not None,
                # Overlapping commitments: the card goes back, not another commitment's abandoned offer.
                previous=(
                    None if observed_ids is None
                    else current.previous if current is not None and current.provisional
                    else current
                ),
            )
            return ids

    def restore(self, conversation_id: str, ids: list[str]) -> bool:
        """A direct commitment published as `ids` recorded nothing: put back the last valid publication before it (the
        card the call still offers). Only while `ids` are still the call's offers, unused and not in flight: a newer
        publication, a redemption or the call's retirement since wins. A newer overlapping commitment carries the
        same card, so whichever of them is current when it fails puts it back. Returns whether it was put back."""
        with self._lock:
            current = self._published.get(conversation_id)
            if (
                current is None or not current.provisional or current.previous is None
                or list(current.offers) != ids or current.reserved
            ):
                return False
            self._published[conversation_id] = current.previous
            return True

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

    def attached(
        self, conversation_id: str, *, refuse_reserved: bool = False, observed_id: str | None = None,
    ) -> Any:
        """Return the attached read-back, if any, and optionally check for a competing redemption.

        `observed_id` is the read-back seen before waiting for a graph snapshot. It may have been
        redeemed by the time the graph writer reads the Conversation.
        """
        with self._lock:
            current = self._published.get(conversation_id)
            if current is None:
                return None
            if observed_id is not None and observed_id in current.redeemed:
                raise OfferConflict(_REDEEMED)
            if current.follow_up is None or current.follow_up[0] not in current.offers:
                return None
            if refuse_reserved and current.follow_up[0] in current.reserved:
                raise OfferConflict(_IN_FLIGHT)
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

    @contextmanager
    def reserve(
        self, conversation_id: str, timeline_id: str, offer_id: str | None, offer: Offer | None,
    ) -> Iterator[_Reservation]:
        """Hold an exact offer until the caller records the Action or exits the reservation.

        The caller passes the generation to the engine and calls `commit` once the graph records
        an Action, including a Rejected Action. Otherwise the offer and its follow-up stay available
        unless a newer publication or retirement superseded them. The lock is free while the caller works.
        """
        with self._lock:
            current = self._published.get(conversation_id)
            if current is None or offer_id is None:
                raise NotOffered(conversation_id)
            offered = current.offers.get(offer_id) or current.redeemed.get(offer_id)
            if offered is None or offer is None or offered._key() != offer._key():
                raise NotOffered(conversation_id)
            if current.timeline_id != timeline_id and (offer_id in current.redeemed or offer_id in current.reserved):
                raise NotOffered(conversation_id)
            if offer_id in current.redeemed:
                raise OfferConflict(_REDEEMED)
            if offer_id in current.reserved:
                raise OfferConflict(_IN_FLIGHT)
            current.reserved.add(offer_id)
            reservation = _Reservation(current.generation)
        try:
            yield reservation
        finally:
            with self._lock:
                current.reserved.remove(offer_id)
                if reservation.recorded:
                    current.redeemed[offer_id] = current.offers.pop(offer_id)
                    # Recorded: a commitment's publication is settled, with nothing to put back.
                    current.provisional, current.previous = False, None

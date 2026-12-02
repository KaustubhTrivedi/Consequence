"""ProposalOffers on its own: ordering of replacements and what a failed submit does to an offer."""

import pytest

from consequence.engine import ConversationClosed, ConversationMismatch, TimelineEnded, UnknownConversation, UnknownTimeline
from consequence.offers import NotOffered, Offer, ProposalOffers

A = Offer("poke", {"counter": "a"}, "participant")
B = Offer("poke", {"counter": "b"}, "participant")


def test_an_older_replacement_arriving_late_is_ignored():
    offers = ProposalOffers()
    offers.replace("c1", "t1", [B], generation=4)

    offers.replace("c1", "t1", [A], generation=2)

    assert offers.offered("c1") == [B]


def test_a_newer_replacement_wins_even_when_it_offers_nothing():
    offers = ProposalOffers()
    offers.replace("c1", "t1", [A], generation=2)
    offers.replace("c1", "t1", [], generation=4)

    offers.replace("c1", "t1", [B], generation=2)

    assert offers.offered("c1") == []


def test_a_replacement_without_a_generation_always_applies():
    offers = ProposalOffers()
    offers.replace("c1", "t1", [A], generation=4)

    offers.replace("c1", "t1", [B])

    assert offers.offered("c1") == [B]


@pytest.mark.parametrize(
    "refusal", [UnknownTimeline, TimelineEnded, ConversationClosed, ConversationMismatch, UnknownConversation]
)
def test_an_offer_stands_when_the_submit_was_refused_before_recording(refusal):
    offers = ProposalOffers()
    offers.offer("c1", "t1", A)

    def refused():
        raise refusal("no")

    with pytest.raises(refusal):
        offers.redeem("c1", A, refused)

    assert offers.offered("c1") == [A]


def test_an_offer_is_used_up_when_the_submit_fails_any_other_way():
    # The Turn may have committed before the failure, so the offer can't stand.
    offers = ProposalOffers()
    offers.offer("c1", "t1", A)

    def broken():
        raise RuntimeError("the call update failed after the Turn committed")

    with pytest.raises(RuntimeError):
        offers.redeem("c1", A, broken)

    assert offers.offered("c1") == []


def test_an_unoffered_submit_is_refused_and_leaves_offers_alone():
    offers = ProposalOffers()
    offers.offer("c1", "t1", A)

    with pytest.raises(NotOffered):
        offers.redeem("c1", B, lambda: "ran")

    assert offers.offered("c1") == [A]

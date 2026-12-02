"""ProposalOffers on its own: ordering of publications, retirement, and what a failed submit does to an offer."""

import pytest

from consequence.engine import ConversationClosed, ConversationMismatch, TimelineEnded, UnknownConversation, UnknownTimeline
from consequence.offers import NotOffered, Offer, ProposalOffers

A = Offer("poke", {"counter": "a"}, "participant")
B = Offer("poke", {"counter": "b"}, "participant")


def test_an_older_publication_arriving_late_is_ignored():
    offers = ProposalOffers()
    assert offers.publish("c1", "t1", [B], generation=4)

    assert not offers.publish("c1", "t1", [A], generation=2)

    assert offers.offered("c1") == [B]


def test_a_newer_publication_wins_even_when_it_offers_nothing():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)
    offers.publish("c1", "t1", [], generation=4)

    assert not offers.publish("c1", "t1", [B], generation=2)

    assert offers.offered("c1") == []


def test_nothing_is_published_for_a_retired_call():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    offers.retire("c1")

    assert offers.offered("c1") == []
    assert not offers.publish("c1", "t1", [B], generation=4)
    assert offers.offered("c1") == []


def test_an_ended_timeline_retires_its_calls_even_ones_that_never_published():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)
    offers.publish("c2", "t2", [A], generation=2)

    offers.retire_timeline("t1")

    assert offers.offered("c1") == []
    assert not offers.publish("c1", "t1", [B], generation=4)
    assert not offers.publish("c3", "t1", [B], generation=2)
    assert offers.offered("c2") == [A]


def test_redeeming_passes_the_offers_generation_and_uses_it_up():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=6)

    assert offers.redeem("c1", A, lambda generation: generation) == 6

    assert offers.offered("c1") == []
    with pytest.raises(NotOffered):
        offers.redeem("c1", A, lambda generation: generation)


def test_an_offer_being_redeemed_cant_be_redeemed_twice_at_once():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    def meanwhile(generation):
        with pytest.raises(NotOffered):
            offers.redeem("c1", A, lambda g: "twice")
        return "once"

    assert offers.redeem("c1", A, meanwhile) == "once"


@pytest.mark.parametrize(
    "refusal", [UnknownTimeline, TimelineEnded, ConversationClosed, ConversationMismatch, UnknownConversation]
)
def test_an_offer_stands_when_the_submit_was_refused_before_recording(refusal):
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A, B], generation=2)

    def refused(generation):
        raise refusal("no")

    with pytest.raises(refusal):
        offers.redeem("c1", A, refused)

    assert offers.offered("c1") == [A, B]


def test_a_refused_offer_is_not_put_back_after_a_newer_publication():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    def refused(generation):
        offers.publish("c1", "t1", [B], generation=4)
        raise ConversationClosed("no")

    with pytest.raises(ConversationClosed):
        offers.redeem("c1", A, refused)

    assert offers.offered("c1") == [B]


def test_a_refused_offer_is_not_put_back_once_the_call_is_retired():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    def refused(generation):
        offers.retire("c1")
        raise ConversationClosed("no")

    with pytest.raises(ConversationClosed):
        offers.redeem("c1", A, refused)

    assert offers.offered("c1") == []


def test_an_offer_is_used_up_when_the_submit_fails_any_other_way():
    # The Turn may have committed before the failure, or the offer is out of date: either way it can't stand.
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    def broken(generation):
        raise RuntimeError("the call update failed after the Turn committed")

    with pytest.raises(RuntimeError):
        offers.redeem("c1", A, broken)

    assert offers.offered("c1") == []


def test_an_unoffered_submit_is_refused_and_leaves_offers_alone():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    with pytest.raises(NotOffered):
        offers.redeem("c1", B, lambda generation: "ran")

    assert offers.offered("c1") == [A]

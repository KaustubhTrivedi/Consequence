"""ProposalOffers on its own: ordering of publications, retirement, and what a failed submit does to an offer."""

import pytest

from consequence.engine import ConversationClosed, ConversationMismatch, TimelineEnded, UnknownConversation, UnknownTimeline
from consequence.offers import NotOffered, Offer, OfferConflict, ProposalOffers

A = Offer("poke", {"counter": "a"}, "participant")
B = Offer("poke", {"counter": "b"}, "participant")


def test_an_older_publication_arriving_late_is_ignored():
    offers = ProposalOffers()
    assert offers.publish("c1", "t1", [B], generation=4)

    assert offers.publish("c1", "t1", [A], generation=2) is None

    assert offers.offered("c1") == [B]


def test_a_newer_publication_wins_even_when_it_offers_nothing():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)
    offers.publish("c1", "t1", [], generation=4)

    assert offers.publish("c1", "t1", [B], generation=2) is None

    assert offers.offered("c1") == []


def test_nothing_is_published_for_a_retired_call():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    offers.retire("c1")

    assert offers.offered("c1") == []
    assert None is offers.publish("c1", "t1", [B], generation=4)
    assert offers.offered("c1") == []


def test_an_ended_timeline_retires_its_calls_even_ones_that_never_published():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)
    offers.publish("c2", "t2", [A], generation=2)

    offers.retire_timeline("t1")

    assert offers.offered("c1") == []
    assert None is offers.publish("c1", "t1", [B], generation=4)
    assert None is offers.publish("c3", "t1", [B], generation=2)
    assert offers.offered("c2") == [A]


def test_each_published_offer_gets_a_fresh_id():
    offers = ProposalOffers()
    [first] = offers.publish("c1", "t1", [A], generation=2)
    [again] = offers.publish("c1", "t1", [A], generation=4)

    assert first != again
    assert offers.offer_ids("c1") == [again]


def test_redeeming_passes_the_offers_generation_and_uses_it_up():
    offers = ProposalOffers()
    [a] = offers.publish("c1", "t1", [A], generation=6)

    with offers.reserve("c1", "t1", a, A) as reservation:
        assert reservation.generation == 6
        reservation.commit()

    assert offers.offered("c1") == []
    offers.publish("c1", "t1", [B], generation=8)
    with pytest.raises(OfferConflict, match="already been redeemed"), offers.reserve("c1", "t1", a, A):
        pytest.fail("A redeemed offer was reserved again")


def test_an_earlier_cards_id_cant_redeem_the_same_offer_made_again():
    offers = ProposalOffers()
    [old] = offers.publish("c1", "t1", [A], generation=2)
    [new] = offers.publish("c1", "t1", [A], generation=4)

    with pytest.raises(NotOffered), offers.reserve("c1", "t1", old, A):
        pytest.fail("A superseded offer was reserved")
    with pytest.raises(NotOffered), offers.reserve("c1", "t1", None, A):
        pytest.fail("An offer was reserved without its id")

    with offers.reserve("c1", "t1", new, A) as reservation:
        assert reservation.generation == 4


def test_a_redemption_finishing_after_a_newer_publication_is_still_recognised():
    offers = ProposalOffers()
    [a] = offers.publish("c1", "t1", [A], generation=2)
    with offers.reserve("c1", "t1", a, A) as reservation:
        [b] = offers.publish("c1", "t1", [B], generation=4)
        reservation.commit()

    assert offers.offer_ids("c1") == [b]
    with pytest.raises(OfferConflict, match="already been redeemed"):
        offers.publish("c1", "t1", [A], generation=4, observed_ids=[a])
    with pytest.raises(OfferConflict, match="already been redeemed"), offers.reserve("c1", "t1", a, A):
        pytest.fail("A redeemed offer was reserved again")


def test_an_id_must_name_the_offer_it_was_given_for():
    offers = ProposalOffers()
    a, _ = offers.publish("c1", "t1", [A, B], generation=2)

    with pytest.raises(NotOffered), offers.reserve("c1", "t1", a, B):
        pytest.fail("The offer id matched different terms")

    assert offers.offered("c1") == [A, B]


def test_an_offer_being_redeemed_cant_be_redeemed_twice_at_once():
    offers = ProposalOffers()
    [a] = offers.publish("c1", "t1", [A], generation=2)

    with offers.reserve("c1", "t1", a, A) as reservation:
        with pytest.raises(OfferConflict, match="being redeemed"), offers.reserve("c1", "t1", a, A):
            pytest.fail("An in-flight offer was reserved again")
        reservation.commit()


@pytest.mark.parametrize(
    "refusal", [UnknownTimeline, TimelineEnded, ConversationClosed, ConversationMismatch, UnknownConversation]
)
def test_an_offer_stands_when_the_submit_was_refused_before_recording(refusal):
    offers = ProposalOffers()
    a, b = offers.publish("c1", "t1", [A, B], generation=2)

    with pytest.raises(refusal), offers.reserve("c1", "t1", a, A):
        raise refusal("no")

    assert offers.offer_ids("c1") == [a, b]
    with offers.reserve("c1", "t1", a, A) as reservation:
        reservation.commit()


def test_a_refused_offer_is_not_put_back_after_a_newer_publication():
    offers = ProposalOffers()
    [a] = offers.publish("c1", "t1", [A], generation=2)

    with pytest.raises(ConversationClosed), offers.reserve("c1", "t1", a, A):
        offers.publish("c1", "t1", [B], generation=4)
        raise ConversationClosed("no")

    assert offers.offered("c1") == [B]


def test_a_refused_offer_is_not_put_back_once_the_call_is_retired():
    offers = ProposalOffers()
    [a] = offers.publish("c1", "t1", [A], generation=2)

    with pytest.raises(ConversationClosed), offers.reserve("c1", "t1", a, A):
        offers.retire("c1")
        raise ConversationClosed("no")

    assert offers.offered("c1") == []


def test_an_offer_is_used_up_when_the_submit_fails_after_recording():
    offers = ProposalOffers()
    [a] = offers.publish("c1", "t1", [A], generation=2)

    with pytest.raises(RuntimeError), offers.reserve("c1", "t1", a, A) as reservation:
        reservation.commit()
        raise RuntimeError("the call update failed after the Turn committed")

    assert offers.offered("c1") == []


def test_an_unoffered_submit_is_refused_and_leaves_offers_alone():
    offers = ProposalOffers()
    offers.publish("c1", "t1", [A], generation=2)

    with pytest.raises(NotOffered), offers.reserve("c1", "t1", "nope", A):
        pytest.fail("An unknown id was reserved")

    assert offers.offered("c1") == [A]


def test_a_direct_commitments_publication_puts_back_the_one_it_replaced_only_while_unused():
    offers = ProposalOffers()
    card = Offer("a", {}, "participant")
    commitment = Offer("b", {}, "participant")
    [card_id] = offers.publish("c", "t", [card], 2)
    ids = offers.publish("c", "t", [commitment], 2, observed_ids=[card_id])
    assert offers.restore("c", ids) is True
    assert offers.offer_ids("c") == [card_id]
    # Once restored, or after a newer publication or a redemption, there is nothing to put back.
    assert offers.restore("c", ids) is False
    ids = offers.publish("c", "t", [commitment], 2, observed_ids=[card_id])
    with offers.reserve("c", "t", ids[0], commitment) as reservation:
        reservation.commit()
    assert offers.restore("c", ids) is False
    assert offers.offer_ids("c") == []


def test_overlapping_direct_commitments_put_back_the_card_not_each_others_offers():
    offers = ProposalOffers()
    card, first, second = Offer("a", {}, "participant"), Offer("b", {}, "participant"), Offer("c", {}, "participant")
    [card_id] = offers.publish("c", "t", [card], 2)
    first_ids = offers.publish("c", "t", [first], 2, observed_ids=[card_id])
    second_ids = offers.publish("c", "t", [second], 2, observed_ids=first_ids)
    # Both Turns record nothing, in either order: the card comes back, never the first commitment's offer.
    assert offers.restore("c", first_ids) is False
    assert offers.restore("c", second_ids) is True
    assert offers.offer_ids("c") == [card_id]

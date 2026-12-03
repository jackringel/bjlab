import pytest

from bjlab import Composition, Rank, Rules, Shoe
from bjlab.core import ShoeExhausted


def test_from_decks_counts():
    c = Composition.from_decks(6)
    assert c.total == 312
    assert c.count(Rank.TEN) == 96
    assert c.count(Rank.ACE) == 24
    assert c.count(Rank.FIVE) == 24
    assert c.decks_remaining == 6.0


def test_from_decks_invalid():
    with pytest.raises(ValueError):
        Composition.from_decks(0)


def test_probabilities():
    c = Composition.from_decks(1)
    probs = c.probabilities()
    assert abs(sum(probs.values()) - 1.0) < 1e-12
    assert probs[Rank.TEN] == 16 / 52
    assert probs[Rank.ACE] == 4 / 52


def test_remove_is_pure():
    c = Composition.from_decks(1)
    c2 = c.remove(Rank.TEN)
    assert c.count(Rank.TEN) == 16
    assert c2.count(Rank.TEN) == 15
    assert c2.total == 51
    assert c2.count(Rank.ACE) == 4


def test_remove_exhausted():
    c = Composition.from_decks(1)
    for _ in range(4):
        c = c.remove(Rank.ACE)
    with pytest.raises(ValueError):
        c.remove(Rank.ACE)


def test_empty_composition_cannot_draw():
    empty = Composition(tuple(0 for _ in Rank))
    with pytest.raises(ValueError):
        empty.p(Rank.TEN)


def test_invalid_counts():
    with pytest.raises(ValueError):
        Composition((1, 2, 3))  # wrong length
    with pytest.raises(ValueError):
        Composition(tuple([-1] + [0] * 9))


def test_shoe_deals_every_card_of_a_full_shoe():
    rules = Rules(n_decks=2)
    shoe = Shoe(rules, seed=1)
    assert shoe.composition == Composition.from_decks(2)
    dealt = [shoe.deal() for _ in range(104)]
    assert Composition(tuple(dealt.count(r) for r in Rank)) == Composition.from_decks(2)
    assert shoe.cards_left == 0
    with pytest.raises(ShoeExhausted):
        shoe.deal()


def test_shoe_composition_tracks_what_is_left():
    shoe = Shoe(Rules(n_decks=1), seed=2)
    card = shoe.deal()
    assert shoe.composition == Composition.from_decks(1).remove(card)


def test_shoe_cut_card():
    shoe = Shoe(Rules(n_decks=1, penetration=0.5), seed=3)
    for _ in range(25):
        shoe.deal()
    assert not shoe.needs_shuffle
    shoe.deal()  # the 26th card reaches the cut
    assert shoe.needs_shuffle
    shoe.shuffle()
    assert not shoe.needs_shuffle and shoe.cards_left == 52


def test_shoe_is_reproducible_by_seed():
    a, b = Shoe(Rules(), seed=7), Shoe(Rules(), seed=7)
    assert [a.deal() for _ in range(50)] == [b.deal() for _ in range(50)]


def test_stacked_shoe_deals_in_order():
    cards = [Rank.ACE, Rank.TEN, Rank.FIVE]
    shoe = Shoe.stacked(Rules(), cards)
    assert [shoe.deal() for _ in range(3)] == cards
    with pytest.raises(ShoeExhausted):
        shoe.deal()

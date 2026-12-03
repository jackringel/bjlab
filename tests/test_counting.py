import pytest

from bjlab import Composition, Rank, Rules, hilo_tag, running_count, true_count
from bjlab.core.counting import HILO_TAGS, composition_for_true_count


def test_hilo_is_balanced():
    # A full deck's tags sum to zero.
    per_deck = {r: (16 if r is Rank.TEN else 4) for r in Rank}
    assert sum(HILO_TAGS[r] * n for r, n in per_deck.items()) == 0


def test_tags():
    assert hilo_tag(Rank.TWO) == 1
    assert hilo_tag(Rank.SIX) == 1
    assert hilo_tag(Rank.SEVEN) == 0
    assert hilo_tag(Rank.NINE) == 0
    assert hilo_tag(Rank.TEN) == -1
    assert hilo_tag(Rank.ACE) == -1


def test_running_count():
    assert running_count([Rank.TWO, Rank.TEN, Rank.ACE, Rank.FIVE]) == 0
    assert running_count([Rank.TWO, Rank.THREE, Rank.SEVEN]) == 2


def test_true_count_exact_decks():
    three_decks = Composition.from_decks(3)
    assert true_count(6, three_decks) == 2.0
    assert true_count(-3, Composition.from_decks(6)) == -0.5


def test_true_count_empty_shoe():
    empty = Composition(tuple(0 for _ in Rank))
    with pytest.raises(ValueError):
        true_count(1, empty)


def tag_sum(composition):
    return sum(HILO_TAGS[r] * composition.count(r) for r in Rank)


def test_true_count_zero_is_the_fresh_shoe():
    rules = Rules(n_decks=6)
    assert composition_for_true_count(rules, 0) == Composition.from_decks(6)


@pytest.mark.parametrize("tc", [-5, -1.5, 0, 2, 4.25, 10])
@pytest.mark.parametrize("decks", [1.0, 3.75, 6.0])
def test_the_prior_has_the_requested_true_count(tc, decks):
    composition = composition_for_true_count(Rules(n_decks=6), tc, decks)
    assert composition.total == pytest.approx(52 * decks)
    # The unseen cards count the opposite of the seen ones.
    running = -tag_sum(composition)
    assert true_count(running, composition) == pytest.approx(tc)


def test_a_positive_count_moves_low_cards_to_high_ones():
    fresh = Composition.from_decks(6)
    rich = composition_for_true_count(Rules(n_decks=6), 4)
    for low in (Rank.TWO, Rank.FOUR, Rank.SIX):
        assert rich.count(low) < fresh.count(low)
    for neutral in (Rank.SEVEN, Rank.EIGHT, Rank.NINE):
        assert rich.count(neutral) == fresh.count(neutral)
    assert rich.count(Rank.TEN) > fresh.count(Rank.TEN)
    # Within the high group, aces and tens keep their 1:4 ratio.
    assert rich.count(Rank.TEN) == pytest.approx(4 * rich.count(Rank.ACE))


def test_depth_scales_the_pool_not_the_proportions():
    rules = Rules(n_decks=6)
    deep = composition_for_true_count(rules, 3, decks_remaining=1.5)
    shallow = composition_for_true_count(rules, 3, decks_remaining=6)
    for rank in Rank:
        assert deep.p(rank) == pytest.approx(shallow.p(rank))


def test_impossible_counts_are_rejected():
    with pytest.raises(ValueError):
        composition_for_true_count(Rules(), 40)
    with pytest.raises(ValueError):
        composition_for_true_count(Rules(), 2, decks_remaining=0)

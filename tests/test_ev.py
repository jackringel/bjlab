import random

import pytest

from bjlab import Action, Composition, DecisionContext, Hand, Rank, Rules
from bjlab.core import advance_total
from bjlab.ev import (
    ActionEVs,
    DealerDistribution,
    action_evs,
    dealer_distribution,
    insurance_ev,
)
from bjlab.store import InMemoryStore

S17 = Rules(dealer_hits_soft_17=False)
H17 = Rules(dealer_hits_soft_17=True)


def only(rank: Rank, n: int = 16) -> Composition:
    """A shoe holding nothing but ``n`` cards of one rank."""
    return Composition(tuple(n if r is rank else 0 for r in Rank))


def spot(cards, upcard, rules=None, **flags) -> DecisionContext:
    """A decision on a fresh shoe minus the player's cards and the upcard."""
    rules = rules or Rules()
    composition = Composition.from_decks(rules.n_decks)
    for card in list(cards) + [upcard]:
        composition = composition.remove(card)
    return DecisionContext(
        hand=Hand(tuple(cards)), upcard=upcard, composition=composition,
        rules=rules, **flags,
    )


# --------------------------------------------------------------------------
# ActionEVs bookkeeping
# --------------------------------------------------------------------------

def test_optimal_action_is_max_ev():
    evs = ActionEVs(stand=-0.54, hit=-0.41, surrender=-0.5)
    assert evs.optimal is Action.HIT
    assert evs.optimal_ev == -0.41
    assert set(evs.as_dict()) == {Action.STAND, Action.HIT, Action.SURRENDER}


def test_illegal_actions_are_excluded():
    evs = ActionEVs(stand=0.1)
    assert evs.as_dict() == {Action.STAND: 0.1}
    assert evs.optimal is Action.STAND


def test_no_priced_actions_raises():
    with pytest.raises(ValueError):
        ActionEVs().optimal


def test_action_evs_round_trip_through_a_dict():
    evs = ActionEVs(stand=-0.1, hit=-0.2, double=-0.4)
    assert ActionEVs.from_dict(evs.to_dict()) == evs


def test_dealer_distribution_validates():
    dd = DealerDistribution(
        p_17=0.14, p_18=0.14, p_19=0.14, p_20=0.18, p_21=0.12,
        p_blackjack=0.05, p_bust=0.23,
    )
    assert dd.p_total(20) == 0.18
    assert dd.standing_totals == (0.14, 0.14, 0.14, 0.18, 0.12)
    with pytest.raises(ValueError):
        dd.p_total(22)
    with pytest.raises(ValueError):
        DealerDistribution(p_17=1.0, p_18=0.5, p_19=0, p_20=0, p_21=0,
                           p_blackjack=0, p_bust=0)


# --------------------------------------------------------------------------
# The dealer recursion
# --------------------------------------------------------------------------

@pytest.mark.parametrize("rules", [S17, H17, Rules(peek=False)])
@pytest.mark.parametrize("upcard", list(Rank))
def test_dealer_distribution_is_a_distribution(rules, upcard):
    composition = Composition.from_decks(rules.n_decks).remove(upcard)
    d = dealer_distribution(upcard, composition, rules)
    total = sum((*d.standing_totals, d.p_blackjack, d.p_bust))
    assert total == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("upcard", [Rank.ACE, Rank.TEN])
def test_peek_conditions_blackjack_away(upcard):
    composition = Composition.from_decks(6).remove(upcard)
    assert dealer_distribution(upcard, composition, Rules(peek=True)).p_blackjack == 0.0
    assert dealer_distribution(upcard, composition, Rules(peek=False)).p_blackjack > 0.0


def test_peek_only_matters_for_ten_and_ace():
    composition = Composition.from_decks(6).remove(Rank.SIX)
    assert (dealer_distribution(Rank.SIX, composition, Rules(peek=True))
            == dealer_distribution(Rank.SIX, composition, Rules(peek=False)))


def test_a_shoe_of_tens_is_deterministic():
    # Six + ten = 16, which must draw, and the only card left busts it.
    assert dealer_distribution(Rank.SIX, only(Rank.TEN), S17).p_bust == 1.0
    # Ten + ten = 20 and stands. (No aces left, so no blackjack to peek for.)
    assert dealer_distribution(Rank.TEN, only(Rank.TEN), S17).p_20 == 1.0


def test_a_shoe_of_aces_separates_h17_from_s17():
    # Six + ace is a soft 17; S17 stands on it, H17 draws another ace to 18.
    assert dealer_distribution(Rank.SIX, only(Rank.ACE), S17).p_17 == 1.0
    assert dealer_distribution(Rank.SIX, only(Rank.ACE), H17).p_18 == 1.0


# Published dealer bust rates for an eight-deck S17 shoe, ten and ace
# conditioned on no blackjack (the only case the player ever acts against).
# Cross-checked against the Monte Carlo below.
_PUBLISHED_BUST_RATES = {
    Rank.TWO: 0.354, Rank.THREE: 0.374, Rank.FOUR: 0.395, Rank.FIVE: 0.418,
    Rank.SIX: 0.423, Rank.SEVEN: 0.262, Rank.EIGHT: 0.244, Rank.NINE: 0.229,
    Rank.TEN: 0.230, Rank.ACE: 0.167,
}


@pytest.mark.parametrize("upcard,expected", sorted(_PUBLISHED_BUST_RATES.items()))
def test_dealer_bust_rates_match_published_tables(upcard, expected):
    rules = Rules(n_decks=8, dealer_hits_soft_17=False)
    composition = Composition.from_decks(8).remove(upcard)
    assert dealer_distribution(upcard, composition, rules).p_bust == pytest.approx(
        expected, abs=0.005
    )


def test_h17_busts_more_often_than_s17():
    # Hitting soft 17 turns some pat hands into draws, and some of those bust.
    for upcard in (Rank.SIX, Rank.ACE):
        composition = Composition.from_decks(6).remove(upcard)
        assert (dealer_distribution(upcard, composition, H17).p_bust
                > dealer_distribution(upcard, composition, S17).p_bust)


def test_dealer_distribution_matches_a_monte_carlo():
    """Independent check: sample the dealer's hand instead of enumerating it.

    40k rounds puts the standard error near 0.0025, so the tolerance below
    is roughly four sigma -- loose enough never to flake, tight enough to
    catch a structural error (a missing peek, S17/H17 the wrong way round,
    card removal not happening).
    """
    rules = Rules(n_decks=6, dealer_hits_soft_17=True)
    rng = random.Random(20260717)
    for upcard in (Rank.SIX, Rank.TEN, Rank.ACE):
        start = Composition.from_decks(6).remove(upcard)
        tally = {outcome: 0 for outcome in (17, 18, 19, 20, 21, "bust")}
        rounds = 0
        while rounds < 40_000:
            outcome = _deal_out_a_dealer_hand(upcard, start, rules, rng)
            if outcome is None:  # dealer blackjack; the player never acts
                continue
            tally[outcome] += 1
            rounds += 1

        exact = dealer_distribution(upcard, start, rules)
        for outcome, p in zip((17, 18, 19, 20, 21), exact.standing_totals):
            assert tally[outcome] / rounds == pytest.approx(p, abs=0.01)
        assert tally["bust"] / rounds == pytest.approx(exact.p_bust, abs=0.01)


def _deal_out_a_dealer_hand(upcard, composition, rules, rng):
    """Play one dealer hand by sampling, returning None on a blackjack."""
    counts = list(composition.counts)

    def draw():
        index = rng.randrange(int(sum(counts)))
        for i, n in enumerate(counts):
            if index < n:
                counts[i] -= 1
                return i + 1
            index -= n
        raise AssertionError("ran off the end of the shoe")

    hole = draw()
    total, soft = advance_total(0, False, int(upcard))
    total, soft = advance_total(total, soft, hole)
    if total == 21:
        return None
    while total < 17 or (total == 17 and soft and rules.dealer_hits_soft_17):
        total, soft = advance_total(total, soft, draw())
    return "bust" if total > 21 else total


# --------------------------------------------------------------------------
# Action EVs
# --------------------------------------------------------------------------

def test_standing_on_a_sure_winner_pays_one():
    # Dealer shows a six with only tens behind it: 16, then bust, every time.
    ctx = DecisionContext(
        hand=Hand((Rank.TEN, Rank.TEN)), upcard=Rank.SIX,
        composition=only(Rank.TEN), rules=S17,
    )
    assert action_evs(ctx).stand == 1.0


def test_busted_hands_price_at_minus_one():
    ctx = DecisionContext(
        hand=Hand((Rank.TEN, Rank.TEN, Rank.FIVE)), upcard=Rank.SIX,
        composition=only(Rank.TEN), rules=S17,
    )
    assert action_evs(ctx).stand == -1.0


def test_a_natural_is_paid_at_the_posted_price():
    assert action_evs(spot([Rank.ACE, Rank.TEN], Rank.SIX)).stand == 1.5
    six_to_five = Rules(blackjack_payout="6_TO_5")
    assert action_evs(
        spot([Rank.ACE, Rank.TEN], Rank.SIX, six_to_five)
    ).stand == pytest.approx(1.2)


def test_a_post_split_twenty_one_is_not_a_natural():
    ctx = spot([Rank.ACE, Rank.TEN], Rank.SIX, is_split_hand=True, splits_so_far=1)
    assert action_evs(ctx).stand < 1.0


def test_doubling_is_twice_one_card_and_a_stand():
    # Eleven against a six with only tens left: the player always makes 21
    # and the dealer always busts, so the double is worth exactly +2.
    ctx = DecisionContext(
        hand=Hand((Rank.SIX, Rank.FIVE)), upcard=Rank.SIX,
        composition=only(Rank.TEN), rules=S17,
    )
    evs = action_evs(ctx)
    assert evs.double == 2.0
    assert evs.optimal is Action.DOUBLE


def test_surrender_is_half_a_bet():
    assert action_evs(spot([Rank.TEN, Rank.SIX], Rank.TEN)).surrender == -0.5


def test_early_surrender_also_buys_out_of_dealer_blackjack():
    """Worth (q - 0.5) / (1 - q) once put in the no-blackjack frame."""
    rules = Rules(late_surrender=False, early_surrender=True)
    ctx = spot([Rank.TEN, Rank.SIX], Rank.ACE, rules)
    q = ctx.composition.p(Rank.TEN)
    assert action_evs(ctx).surrender == pytest.approx((q - 0.5) / (1 - q))
    # Against an ace that is a far better deal than handing over half a bet.
    assert action_evs(ctx).surrender > -0.3


# Spots where the right answer is settled, several of them famously close.
# Six decks, H17, DAS, late surrender unless the case says otherwise.
_NO_SURRENDER = Rules(late_surrender=False)
_KNOWN_PLAYS = [
    ("hard 16 v ten: hit, by a hair", [Rank.TEN, Rank.SIX], Rank.TEN, _NO_SURRENDER, Action.HIT),
    ("hard 12 v four: stand, by a hair", [Rank.TEN, Rank.TWO], Rank.FOUR, None, Action.STAND),
    ("hard 11 v ten: double", [Rank.SIX, Rank.FIVE], Rank.TEN, None, Action.DOUBLE),
    ("soft 18 v nine: hit", [Rank.ACE, Rank.SEVEN], Rank.NINE, None, Action.HIT),
    ("soft 18 v six: double", [Rank.ACE, Rank.SEVEN], Rank.SIX, None, Action.DOUBLE),
    ("eights v ten: split", [Rank.EIGHT, Rank.EIGHT], Rank.TEN, _NO_SURRENDER, Action.SPLIT),
    ("aces v six: split", [Rank.ACE, Rank.ACE], Rank.SIX, None, Action.SPLIT),
    ("tens v six: stand", [Rank.TEN, Rank.TEN], Rank.SIX, None, Action.STAND),
    ("hard 16 v ace: surrender", [Rank.TEN, Rank.SIX], Rank.ACE, None, Action.SURRENDER),
    ("hard 15 v ten: surrender", [Rank.TEN, Rank.FIVE], Rank.TEN, None, Action.SURRENDER),
]


@pytest.mark.parametrize("name,cards,upcard,rules,expected", _KNOWN_PLAYS,
                         ids=[c[0] for c in _KNOWN_PLAYS])
def test_known_basic_strategy_plays(name, cards, upcard, rules, expected):
    assert action_evs(spot(cards, upcard, rules)).optimal is expected


def test_sixteen_versus_ten_is_the_coin_flip_it_is_famous_for():
    evs = action_evs(spot([Rank.TEN, Rank.SIX], Rank.TEN))
    assert evs.hit == pytest.approx(-0.54, abs=0.01)
    assert evs.stand == pytest.approx(-0.54, abs=0.01)
    assert 0 < evs.hit - evs.stand < 0.01


def test_card_removal_reaches_the_evs():
    """Two sixteens that differ only in which cards made them."""
    ten_six = action_evs(spot([Rank.TEN, Rank.SIX], Rank.TEN))
    nine_seven = action_evs(spot([Rank.NINE, Rank.SEVEN], Rank.TEN))
    assert ten_six.stand != nine_seven.stand
    # Holding the ten leaves the shoe poorer in tens, so the dealer's twenty
    # is less likely and standing is worth more.
    assert ten_six.stand < nine_seven.stand


def test_split_evs_respond_to_the_split_rules():
    aces, six = [Rank.ACE, Rank.ACE], Rank.SIX
    frozen = action_evs(spot(aces, six, Rules(hit_split_aces=False))).split
    playable = action_evs(spot(aces, six, Rules(hit_split_aces=True))).split
    resplittable = action_evs(spot(aces, six, Rules(rsa=True))).split
    assert playable > frozen
    assert resplittable > frozen


def test_illegal_actions_are_not_priced():
    evs = action_evs(spot([Rank.TEN, Rank.SIX, Rank.TWO], Rank.SIX))
    assert evs.double is None and evs.split is None and evs.surrender is None
    assert evs.stand is not None and evs.hit is not None


def test_a_store_caches_the_answer():
    store = InMemoryStore()
    ctx = spot([Rank.TEN, Rank.SIX], Rank.TEN)
    first = action_evs(ctx, store)
    assert first == action_evs(ctx, store)
    assert first == action_evs(ctx)
    assert len(store._data) == 1


def test_insurance_ev():
    # Off the top of six decks, less the dealer's ace: 96 tens in 311 cards.
    shoe = Composition.from_decks(6).remove(Rank.ACE)
    assert insurance_ev(shoe) == pytest.approx(3 * 96 / 311 - 1)
    assert insurance_ev(only(Rank.TEN)) == pytest.approx(2.0)  # always pays 2:1
    assert insurance_ev(only(Rank.FIVE)) == pytest.approx(-1.0)

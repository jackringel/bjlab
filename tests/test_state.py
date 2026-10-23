import pytest

from bjlab import Action, Composition, DecisionContext, Hand, Rank, Rules


def spot(cards, upcard=Rank.SIX, rules=None, **flags):
    """A DecisionContext on a fresh 6-deck shoe minus the visible cards."""
    rules = rules or Rules()
    composition = Composition.from_decks(rules.n_decks)
    for card in list(cards) + [upcard]:
        composition = composition.remove(card)
    return DecisionContext(
        hand=Hand(tuple(cards)),
        upcard=upcard,
        composition=composition,
        rules=rules,
        **flags,
    )


def test_two_card_hand_has_everything():
    actions = spot([Rank.EIGHT, Rank.EIGHT]).available_actions()
    assert actions == {
        Action.STAND, Action.HIT, Action.DOUBLE, Action.SPLIT, Action.SURRENDER
    }


def test_third_card_kills_double_split_and_surrender():
    actions = spot([Rank.FIVE, Rank.THREE, Rank.FOUR]).available_actions()
    assert actions == {Action.STAND, Action.HIT}


def test_restricted_double_rules():
    nine_ten_eleven = Rules(double_rule="NINE_TEN_ELEVEN")
    assert Action.DOUBLE in spot([Rank.SIX, Rank.THREE], rules=nine_ten_eleven).available_actions()
    assert Action.DOUBLE not in spot([Rank.SIX, Rank.TWO], rules=nine_ten_eleven).available_actions()

    eleven_only = Rules(double_rule="ELEVEN_ONLY")
    assert Action.DOUBLE in spot([Rank.SIX, Rank.FIVE], rules=eleven_only).available_actions()
    assert Action.DOUBLE not in spot([Rank.SIX, Rank.FOUR], rules=eleven_only).available_actions()


def test_restricted_double_rules_exclude_soft_hands():
    # A,8 is a soft 19, not a doubleable "9".
    rules = Rules(double_rule="NINE_TEN_ELEVEN")
    assert Action.DOUBLE not in spot([Rank.ACE, Rank.EIGHT], rules=rules).available_actions()
    # ... but with no restriction it doubles like anything else.
    assert Action.DOUBLE in spot([Rank.ACE, Rank.EIGHT]).available_actions()


def test_das_gates_doubling_a_split_hand():
    no_das = Rules(das=False)
    assert Action.DOUBLE not in spot(
        [Rank.FIVE, Rank.SIX], rules=no_das, is_split_hand=True
    ).available_actions()
    assert Action.DOUBLE in spot(
        [Rank.FIVE, Rank.SIX], rules=Rules(das=True), is_split_hand=True
    ).available_actions()


def test_split_respects_the_hand_limit():
    rules = Rules(max_hands_after_splits=4)  # three splits
    for splits in (0, 1, 2):
        assert Action.SPLIT in spot(
            [Rank.EIGHT, Rank.EIGHT], rules=rules, splits_so_far=splits, is_split_hand=splits > 0
        ).available_actions()
    assert Action.SPLIT not in spot(
        [Rank.EIGHT, Rank.EIGHT], rules=rules, splits_so_far=3, is_split_hand=True
    ).available_actions()


def test_no_split_at_all_when_one_hand_is_the_limit():
    assert Action.SPLIT not in spot(
        [Rank.EIGHT, Rank.EIGHT], rules=Rules(max_hands_after_splits=1)
    ).available_actions()


def test_resplitting_aces_needs_rsa():
    pair = [Rank.ACE, Rank.ACE]
    assert Action.SPLIT in spot(pair, rules=Rules(rsa=False)).available_actions()
    assert Action.SPLIT not in spot(
        pair, rules=Rules(rsa=False), splits_so_far=1, is_split_hand=True, is_split_aces=True
    ).available_actions()
    assert Action.SPLIT in spot(
        pair, rules=Rules(rsa=True), splits_so_far=1, is_split_hand=True, is_split_aces=True
    ).available_actions()


def test_split_aces_get_one_card_and_stop():
    frozen = spot(
        [Rank.ACE, Rank.SEVEN], rules=Rules(hit_split_aces=False),
        is_split_hand=True, is_split_aces=True,
    ).available_actions()
    assert frozen == {Action.STAND}

    playable = spot(
        [Rank.ACE, Rank.SEVEN], rules=Rules(hit_split_aces=True),
        is_split_hand=True, is_split_aces=True,
    ).available_actions()
    assert Action.HIT in playable and Action.DOUBLE in playable


def test_surrender_rules():
    hand = [Rank.TEN, Rank.SIX]
    assert Action.SURRENDER in spot(hand).available_actions()
    assert Action.SURRENDER not in spot(
        hand, rules=Rules(late_surrender=False)
    ).available_actions()
    assert Action.SURRENDER in spot(
        hand, rules=Rules(late_surrender=False, early_surrender=True)
    ).available_actions()
    # Post-split surrender is its own rule.
    assert Action.SURRENDER not in spot(hand, is_split_hand=True).available_actions()
    assert Action.SURRENDER in spot(
        hand, rules=Rules(surrender_after_split=True), is_split_hand=True
    ).available_actions()


def test_busted_hand_can_only_stand():
    # Not a real decision point, but it must not explode.
    actions = spot([Rank.TEN, Rank.TEN, Rank.FIVE]).available_actions()
    assert actions == {Action.STAND}


@pytest.mark.parametrize("rule", ["NINE_TEN_ELEVEN", "TEN_ELEVEN", "ELEVEN_ONLY"])
def test_eleven_is_doubleable_under_every_rule(rule):
    assert Action.DOUBLE in spot(
        [Rank.SIX, Rank.FIVE], rules=Rules(double_rule=rule)
    ).available_actions()

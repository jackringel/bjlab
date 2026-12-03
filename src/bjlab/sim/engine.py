"""The shoe-simulation engine: deal rounds, bucket them by true count."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from dataclasses import dataclass

from ..core import Rules, Shoe, ShoeExhausted
from ..store import Store
from ..strategy import DeviationChart, StrategyChart, generate_basic_strategy, insurance_index
from .player import Counter, Player
from .round import play_round


@dataclass(frozen=True)
class SimConfig:
    rules: Rules
    n_rounds: int = 1_000_000
    seed: int | None = None

    def __post_init__(self) -> None:
        if self.n_rounds < 1:
            raise ValueError("n_rounds must be positive")


@dataclass(frozen=True)
class TrueCountBucket:
    """Stats for rounds whose floored true count fell in this bucket.

    EV/variance are per round of one unit flat-bet -- bet sizing is Layer
    4's job, applied on top of these. ``n_rounds`` is the sample size
    behind them: the standard error of ``ev_per_round`` is
    ``sqrt(var_per_round / n_rounds)``, which gets wide at rare counts.
    """

    true_count: int
    frequency: float      # share of all rounds
    ev_per_round: float   # units of initial bet
    var_per_round: float  # units^2
    n_rounds: int

    @property
    def ev_standard_error(self) -> float:
        return math.sqrt(self.var_per_round / self.n_rounds)


@dataclass(frozen=True)
class SimResult:
    config: SimConfig
    buckets: tuple[TrueCountBucket, ...]

    @property
    def total_frequency(self) -> float:
        return sum(b.frequency for b in self.buckets)

    @property
    def ev_per_round(self) -> float:
        """Flat-bet EV per round over all counts (the game's base edge)."""
        return sum(b.frequency * b.ev_per_round for b in self.buckets)

    def to_dict(self) -> dict:
        """JSON-ready payload for ``bjlab.store`` (and ``bjlab sim --json``)."""
        return {
            "rules": self.config.rules.to_dict(),
            "n_rounds": self.config.n_rounds,
            "seed": self.config.seed,
            "buckets": [
                {
                    "true_count": b.true_count,
                    "frequency": b.frequency,
                    "ev_per_round": b.ev_per_round,
                    "var_per_round": b.var_per_round,
                    "n_rounds": b.n_rounds,
                }
                for b in self.buckets
            ],
        }

    @staticmethod
    def from_dict(payload: dict) -> "SimResult":
        config = SimConfig(
            rules=Rules(**payload["rules"]),
            n_rounds=payload["n_rounds"],
            seed=payload["seed"],
        )
        return SimResult(
            config=config,
            buckets=tuple(TrueCountBucket(**b) for b in payload["buckets"]),
        )


def simulate(
    config: SimConfig,
    strategy: StrategyChart | None = None,
    deviations: DeviationChart | None = None,
    store: Store | None = None,
) -> SimResult:
    """Run the Monte Carlo shoe sim.

    Deals ``config.n_rounds`` rounds heads-up from a ``Shoe``, reshuffling
    at the cut card (``rules.penetration``). Every hand is played per
    ``strategy`` (generated from Layer 2 -- or fetched from ``store`` --
    when not supplied), overridden by ``deviations`` when given. Playing
    deviations includes the insurance index (``strategy.insurance_index``);
    without them the player plays basic strategy and never insures.

    Each round is recorded under its floored true count *at the moment of
    betting* (before the deal), which is the count a bet spread keys on.

    Results are cached in ``store`` keyed by the rules, the round count,
    the seed and the charts played -- but only for a fixed ``seed``, since
    an unseeded run is not reproducible.
    """
    rules = config.rules
    if strategy is None:
        strategy = generate_basic_strategy(rules, store)
    player = Player(
        chart=strategy,
        deviations=deviations,
        insurance_index=(
            None if deviations is None
            else insurance_index(rules, deviations.decks_remaining)
        ),
    )

    if store is None or config.seed is None:
        return _run(config, player)
    payload = store.get_or_compute(
        sim_key(config, strategy, deviations), lambda: _run(config, player).to_dict()
    )
    return SimResult.from_dict(payload)


def sim_key(
    config: SimConfig, strategy: StrategyChart, deviations: DeviationChart | None
) -> str:
    """Store key for one sim: inputs plus a fingerprint of the charts played."""
    charts = {
        "table": strategy.to_dict()["table"],
        "deviations": None if deviations is None else deviations.to_dict()["deviations"],
    }
    digest = hashlib.sha256(
        json.dumps(charts, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    return f"sim:{config.rules.stable_id()}:{config.n_rounds}:{config.seed}:{digest}"


def _run(config: SimConfig, player: Player) -> SimResult:
    rules = config.rules
    shoe = Shoe(rules, config.seed)
    counter = Counter()
    tallies: dict[int, _Tally] = defaultdict(_Tally)

    played = 0
    while played < config.n_rounds:
        if shoe.needs_shuffle:
            shoe.shuffle()
            counter.reset()
        bet_count = math.floor(counter.true_count(shoe.cards_left))
        try:
            result = play_round(shoe, counter, player, rules)
        except ShoeExhausted:
            # Only at penetrations no casino deals: void the round as a
            # misdeal and start a fresh shoe.
            shoe.shuffle()
            counter.reset()
            continue
        tallies[bet_count].add(result)
        played += 1

    buckets = tuple(
        tallies[tc].bucket(tc, played) for tc in sorted(tallies)
    )
    return SimResult(config=config, buckets=buckets)


class _Tally:
    """Running sums for one true count: enough for a mean and a variance."""

    def __init__(self) -> None:
        self.n = 0
        self.total = 0.0
        self.total_sq = 0.0

    def add(self, result: float) -> None:
        self.n += 1
        self.total += result
        self.total_sq += result * result

    def bucket(self, true_count: int, all_rounds: int) -> TrueCountBucket:
        mean = self.total / self.n
        # Sample variance (n - 1); a single observation has none to speak of.
        var = 0.0
        if self.n > 1:
            var = max(0.0, (self.total_sq - self.n * mean * mean) / (self.n - 1))
        return TrueCountBucket(
            true_count=true_count,
            frequency=self.n / all_rounds,
            ev_per_round=mean,
            var_per_round=var,
            n_rounds=self.n,
        )

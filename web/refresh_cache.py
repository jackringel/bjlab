"""Rebuild ``web/cache/``: what the website starts with after a reboot.

The default game's basic strategy and deviations, and its heads-up
simulations at the UI's default seed (1M and 10M rounds, with and without
deviations), as store entries under readable names. Fetch-or-compute
against the local cache, so this is quick when they already exist; from
nothing it takes about an hour, nearly all of it the deviation chart.

Run it after changing the EV math, the sim, or ``Rules`` (which changes
every key), then commit ``web/cache/``:

    python web/refresh_cache.py
"""

import json
from pathlib import Path

from bjlab import Rules
from bjlab.sim import SimConfig, sim_key, simulate
from bjlab.store import JsonStore
from bjlab.strategy import (
    basic_strategy_key,
    deviations_key,
    generate_basic_strategy,
    generate_deviations,
)
from bjlab.strategy.deviations import DEFAULT_TRUE_COUNTS

CACHE = Path(__file__).resolve().parent / "cache"


def main() -> None:
    store = JsonStore()
    rules = Rules()
    chart = generate_basic_strategy(rules, store)
    deviations = generate_deviations(rules, store=store)

    keys = {
        "basic-strategy": basic_strategy_key(rules),
        "deviations": deviations_key(rules, DEFAULT_TRUE_COUNTS, None),
    }
    for n_rounds, rounds_label in ((1_000_000, "1M"), (10_000_000, "10M")):
        for played, played_label in ((None, "basic"), (deviations, "deviations")):
            config = SimConfig(rules, n_rounds, 0)
            simulate(config, chart, played, store)
            keys[f"sim-{rounds_label}-{played_label}"] = sim_key(config, chart, played)

    CACHE.mkdir(exist_ok=True)
    for name, key in keys.items():
        path = CACHE / f"{name}.json"
        path.write_text(json.dumps({"key": key, "value": store.get(key)}), encoding="utf-8")
        print(f"{path.name}: {key}")


if __name__ == "__main__":
    main()

"""The Streamlit UI, driven headlessly with Streamlit's AppTest.

Skipped when Streamlit (the ``ui`` extra) is not installed. Every test
gets its own cache directory, seeded with the golden chart so nothing
spends a minute deriving one.
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from bjlab import Rules  # noqa: E402
from bjlab.store import JsonStore  # noqa: E402
from bjlab.strategy import basic_strategy_key  # noqa: E402

APP = Path(__file__).resolve().parent.parent / "src" / "bjlab" / "ui" / "app.py"
GOLDEN = Path(__file__).parent / "data" / "basic_6d_h17_das_ls.json"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("BJLAB_CACHE_DIR", str(tmp_path))
    JsonStore(tmp_path).put(
        basic_strategy_key(Rules()), json.loads(GOLDEN.read_text(encoding="utf-8"))
    )
    at = AppTest.from_file(str(APP), default_timeout=60)
    return at.run()


def labelled(elements, label):
    (match,) = [e for e in elements if e.label.startswith(label)]
    return match


def test_every_tab_renders(app):
    assert not app.exception
    assert app.title[0].value == "Card Counting Calculator"


def test_hand_ev_prices_the_default_hand(app):
    # A,7 v 9 hits.
    assert any("Best play: hit" in m.value for m in app.markdown)


def test_a_bad_hand_is_a_warning_not_a_crash(app):
    labelled(app.text_input, "Your cards").set_value("A,Z").run()
    assert not app.exception
    assert any("Unrecognized card" in w.value for w in app.warning)


def test_strategy_tab_draws_the_cached_chart(app):
    assert any("bj-chart" in h.proto.body for h in app.get("html"))


def _ranking_table(app):
    (table,) = [d.value for d in app.dataframe if "Rank" in d.value.columns]
    return table


def test_strategy_tab_ranks_the_charts_hands(app):
    assert any("a 0.526% house edge" in c.value for c in app.caption)
    assert "Starting hands ranked by EV" in [e.label for e in app.expander]
    by_hand = _ranking_table(app)
    assert len(by_hand) == 33 and by_hand["Hand"].iloc[0] == "T,T"

    labelled(app.radio, "Rank").set_value("By hand and dealer upcard").run()
    assert not app.exception
    by_upcard = _ranking_table(app)
    assert len(by_upcard) == 330 and by_upcard["Play"].iloc[-1] == "surrender"


def test_simulation_feeds_the_bankroll_tab(app):
    labelled(app.select_slider, "Rounds").set_value("100k")
    labelled(app.button, "Run").click().run()
    assert not app.exception
    assert "Flat-bet EV per round" in [m.label for m in app.metric]
    assert "EV per hour" in [m.label for m in app.metric]
    assert "Risk of ruin" in [m.label for m in app.metric]


def test_sim_results_survive_a_new_session(app, tmp_path):
    labelled(app.select_slider, "Rounds").set_value("100k")
    labelled(app.button, "Run").click().run()

    fresh = AppTest.from_file(str(APP), default_timeout=60).run()
    labelled(fresh.select_slider, "Rounds").set_value("100k").run()
    assert "Flat-bet EV per round" in [m.label for m in fresh.metric]


def test_a_full_table(app):
    labelled(app.slider, "Players").set_value(5).run()
    assert not app.exception
    assert labelled(app.slider, "Your seat").value == 5
    assert labelled(app.number_input, "Rounds per hour").value == 70


# The website: the same page, started from web/cache/ and with nothing slow
# in the background.

WEBSITE = Path(__file__).resolve().parent.parent / "web" / "streamlit_app.py"


@pytest.fixture
def website(tmp_path, monkeypatch):
    monkeypatch.setenv("BJLAB_CACHE_DIR", str(tmp_path))
    return AppTest.from_file(str(WEBSITE), default_timeout=60).run()


def test_the_website_starts_with_the_default_games_charts_and_sims(website):
    # Nothing derived or run: all of it comes from web/cache/. This also
    # catches those files going stale when a cache key changes.
    assert not website.exception
    assert any("bj-chart" in h.proto.body for h in website.get("html"))
    assert any("Insurance: take it" in c.value for c in website.caption)
    assert "Flat-bet EV per round" in [m.label for m in website.metric]


def test_the_website_does_not_derive_deviations(website):
    labelled(website.radio, "Dealer on soft 17").set_value("Stands (S17)").run()
    assert not website.exception
    assert "Derive deviations" not in [b.label for b in website.button]
    assert any("on your own machine" in i.value for i in website.info)


@pytest.mark.slow
def test_the_website_derives_basic_strategy_in_a_child_process(website, tmp_path):
    labelled(website.radio, "Dealer on soft 17").set_value("Stands (S17)").run()
    labelled(website.button, "Derive basic strategy").click().run(timeout=300)
    assert not website.exception
    assert JsonStore(tmp_path).get(basic_strategy_key(Rules(dealer_hits_soft_17=False)))
    assert any("Basic strategy: 6 decks, S17" in h.proto.body for h in website.get("html"))

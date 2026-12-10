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
    assert app.title[0].value == "bjlab"


def test_hand_ev_prices_the_default_hand(app):
    # A,7 v 9 hits.
    assert any("Best play: hit" in m.value for m in app.markdown)


def test_a_bad_hand_is_a_warning_not_a_crash(app):
    labelled(app.text_input, "Your cards").set_value("A,Z").run()
    assert not app.exception
    assert any("Unrecognized card" in w.value for w in app.warning)


def test_strategy_tab_draws_the_cached_chart(app):
    assert any("bj-chart" in h.proto.body for h in app.get("html"))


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

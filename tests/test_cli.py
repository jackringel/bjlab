import json
from pathlib import Path

import pytest

from bjlab import Action, Rank, Rules
from bjlab.cli import main
from bjlab.store import JsonStore
from bjlab.strategy import Deviation, DeviationChart, basic_strategy_key, deviations_key

GOLDEN = Path(__file__).parent / "data" / "basic_6d_h17_das_ls.json"


def test_help_exits_zero():
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0


def test_version_exits_zero():
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0


def test_no_command_is_an_error():
    with pytest.raises(SystemExit) as e:
        main([])
    assert e.value.code == 2


def test_ev_prices_a_hand(capsys):
    assert main(["ev", "--hand", "A,7", "--upcard", "6"]) == 0
    out = capsys.readouterr().out
    assert "soft 18" in out
    best = next(line for line in out.splitlines() if "<- best" in line)
    assert "DOUBLE" in best


def test_ev_reads_a_rules_file(tmp_path, capsys):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"late_surrender": False}), encoding="utf-8")
    assert main(["ev", "--hand", "10,6", "--upcard", "10", "--rules", str(rules)]) == 0
    out = capsys.readouterr().out
    assert "no surrender" in out and "SURRENDER" not in out


def test_ev_rejects_bad_cards(capsys):
    assert main(["ev", "--hand", "A,Z", "--upcard", "6"]) == 1
    assert "Unrecognized card" in capsys.readouterr().err


def test_ev_rejects_unknown_rules_fields(tmp_path, capsys):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"dealer_hits_soft_18": True}), encoding="utf-8")
    assert main(["ev", "--hand", "10,6", "--upcard", "10", "--rules", str(rules)]) == 1
    assert "dealer_hits_soft_18" in capsys.readouterr().err


def test_deviations_serves_a_cached_chart(tmp_path, capsys):
    chart = DeviationChart(
        rules=Rules(),
        deviations=(Deviation(
            key=("hard", 16, Rank.TEN), index=0.2, direction="at_or_above",
            action=Action.STAND, basic_action=Action.HIT,
        ),),
        true_counts=tuple(range(-5, 11)),
    )
    JsonStore(tmp_path).put(
        deviations_key(Rules(), chart.true_counts, None), chart.to_dict()
    )
    assert main(["deviations", "--cache-dir", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert "Deriving" not in captured.err
    assert "Hard 16 v T" in captured.out and "STAND" in captured.out and "+0.2" in captured.out


@pytest.mark.parametrize("counts", ["1:5", "-5:-1", "nonsense"])
def test_deviations_rejects_bad_count_ranges(counts, capsys):
    assert main(["deviations", "--no-cache", "--counts", counts]) == 1
    assert "--counts" in capsys.readouterr().err


def test_strategy_serves_a_cached_chart(tmp_path, capsys):
    # Seed the cache so the test does not spend a minute deriving the chart.
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    JsonStore(tmp_path).put(basic_strategy_key(Rules()), golden)

    out_json = tmp_path / "chart.json"
    assert main(["strategy", "--cache-dir", str(tmp_path), "--json", str(out_json)]) == 0
    captured = capsys.readouterr()
    assert "Deriving" not in captured.err  # served from the cache
    assert "Hard 16" in captured.out and "Rh" in captured.out
    assert "EV -0.526% per round" in captured.out
    assert json.loads(out_json.read_text(encoding="utf-8"))["table"] == golden["table"]


def _seed_basic_strategy(cache_dir):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    JsonStore(cache_dir).put(basic_strategy_key(Rules()), golden)


def test_rank_ranks_the_cached_charts_hands(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    out_json = tmp_path / "rank.json"
    assert main(["rank", "--cache-dir", str(tmp_path), "--json", str(out_json)]) == 0
    captured = capsys.readouterr()
    assert "Deriving" not in captured.err
    lines = captured.out.splitlines()
    assert lines[3].split()[:2] == ["1", "T,T"] and "Hard 16" in lines[35]
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(saved["rows"]) == 33 and len(saved["cells"]) == 330


def test_rank_by_upcard(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    assert main(["rank", "--by-upcard", "--cache-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert any(line.split()[:5] == ["330", "8,8", "A", "surrender", "-0.5000"]
               for line in out.splitlines())


def test_sim_runs_and_saves_results(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    out_json = tmp_path / "sim.json"
    args = ["sim", "--rounds", "3000", "--cache-dir", str(tmp_path), "--json", str(out_json)]
    assert main(args) == 0
    captured = capsys.readouterr()
    assert "Deriving" not in captured.err
    assert "3,000 rounds" in captured.out and "Flat-bet EV" in captured.out
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["n_rounds"] == 3000 and saved["buckets"]


def test_session_from_a_saved_sim(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    sim_json = tmp_path / "sim.json"
    main(["sim", "--rounds", "3000", "--cache-dir", str(tmp_path), "--json", str(sim_json)])
    capsys.readouterr()

    spread = json.dumps({"0": 10, "2": 50})
    assert main(["session", "--sim", str(sim_json), "--bankroll", "5000",
                 "--spread", spread]) == 0
    out = capsys.readouterr().out
    assert "TC >= +2" in out and "Risk of ruin" in out and "N0" in out


def test_session_kelly_runs_the_sim_itself(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    args = ["session", "--rounds", "50000", "--cache-dir", str(tmp_path),
            "--bankroll", "10000", "--kelly", "--min-bet", "10"]
    assert main(args) == 0
    assert "0.5 Kelly spread" in capsys.readouterr().out


def test_session_needs_a_spread_or_kelly(capsys):
    with pytest.raises(SystemExit) as e:
        main(["session", "--bankroll", "1000"])
    assert e.value.code == 2


def test_session_rejects_a_bad_spread(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    sim_json = tmp_path / "sim.json"
    main(["sim", "--rounds", "1000", "--cache-dir", str(tmp_path), "--json", str(sim_json)])
    capsys.readouterr()
    assert main(["session", "--sim", str(sim_json), "--bankroll", "1000",
                 "--spread", "[1, 2]"]) == 1
    assert "--spread" in capsys.readouterr().err


def test_charts_lists_prints_and_exports(tmp_path, capsys):
    assert main(["charts", "--cache-dir", str(tmp_path)]) == 0
    assert "No saved charts" in capsys.readouterr().out

    _seed_basic_strategy(tmp_path)
    assert main(["charts", "--cache-dir", str(tmp_path)]) == 0
    listing = capsys.readouterr().out
    assert "1. 6 decks, H17" in listing and "basic strategy" in listing

    page = tmp_path / "chart.html"
    assert main(["charts", "1", "--cache-dir", str(tmp_path), "--html", str(page)]) == 0
    assert "Hard 16" in capsys.readouterr().out
    assert "<!doctype html>" in page.read_text(encoding="utf-8")


def test_charts_rejects_a_bad_number(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    assert main(["charts", "5", "--cache-dir", str(tmp_path)]) == 1
    assert "1 to 1" in capsys.readouterr().err


def test_sim_and_session_at_a_full_table(tmp_path, capsys):
    _seed_basic_strategy(tmp_path)
    sim_json = tmp_path / "sim.json"
    assert main(["sim", "--rounds", "2000", "--players", "5", "--seat", "2",
                 "--cache-dir", str(tmp_path), "--json", str(sim_json)]) == 0
    assert "5 players, you in seat 2" in capsys.readouterr().out
    assert main(["session", "--sim", str(sim_json), "--bankroll", "1000",
                 "--spread", '{"0": 10}']) == 0
    assert "at 70 rounds an hour (5 players" in capsys.readouterr().out


def test_ui_launches_streamlit_on_the_app(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    launched = {}

    class FakeServer:
        def __init__(self, command, env):
            launched["command"], launched["env"] = command, env

        def wait(self):
            return 0

    monkeypatch.setattr("bjlab.cli.subprocess.Popen", FakeServer)
    args = ["ui", "--cache-dir", str(tmp_path), "--port", "8600", "--no-browser"]
    assert main(args) == 0
    command = launched["command"]
    assert command[1:4] == ["-m", "streamlit", "run"]
    assert command[4].endswith("app.py") and Path(command[4]).exists()
    assert "--server.headless" in command and "8600" in command
    assert launched["env"]["BJLAB_CACHE_DIR"] == str(tmp_path.resolve())

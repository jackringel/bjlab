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


@pytest.mark.parametrize("command", [["sim"], ["session"]])
def test_planned_commands_report_not_implemented(command, capsys):
    assert main(command) == 2
    assert "not implemented" in capsys.readouterr().err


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
    assert "hard 16 v T" in captured.out and "STAND" in captured.out and "+0.2" in captured.out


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
    assert "hard 16" in captured.out and "Rh" in captured.out
    assert json.loads(out_json.read_text(encoding="utf-8"))["table"] == golden["table"]

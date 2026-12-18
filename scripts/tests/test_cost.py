"""Tests for scripts/cost.py aggregation (az mocked)."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _completed(returncode=0, stdout=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


def _quiet(monkeypatch, cost):
    monkeypatch.setattr(cost, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(cost, "run", lambda *a, **k: None)


def test_cost_sums_pretax(monkeypatch, capsys):
    import cost

    _quiet(monkeypatch, cost)
    items = [{"pretaxCost": "1.50"}, {"pretaxCost": 2}, {"pretaxCost": None}]
    monkeypatch.setattr(cost, "run_capture", lambda *a, **k: _completed(0, json.dumps(items)))
    assert cost.main([]) == 0
    assert "$3.50" in capsys.readouterr().err


def test_cost_query_failure(monkeypatch):
    import cost

    _quiet(monkeypatch, cost)
    monkeypatch.setattr(cost, "run_capture", lambda *a, **k: _completed(1))
    assert cost.main([]) == 1


def test_cost_invalid_json(monkeypatch):
    import cost

    _quiet(monkeypatch, cost)
    monkeypatch.setattr(cost, "run_capture", lambda *a, **k: _completed(0, "{not json"))
    assert cost.main([]) == 1


def test_cost_date_helpers():
    from datetime import date

    import cost

    assert cost._today() == date.today().isoformat()
    assert cost._start_date(0) == date.today().isoformat()

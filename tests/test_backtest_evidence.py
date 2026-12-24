"""Traceable backtest evidence packs: MCP view, CLI export, audit CLI pack and verification."""
import copy
import json
import os
import subprocess
import sys
from pathlib import Path

from arthera_finance import api, server
from arthera_finance import backtest_evidence as evidence

SRC = Path(__file__).resolve().parents[1] / "src"


def bars(days=12):
    rows = []
    for i in range(days):
        close = 10 + (i % 5) * 1.5 - (i % 3)
        opening = close - 0.5
        rows.append({"date": f"2026-02-{i + 1:02d}", "open": opening, "high": max(opening, close) + 0.2,
                     "low": min(opening, close) - 0.2, "close": close})
    return {"TEST": rows}


def request(**overrides):
    base = {"data": bars(), "strategy": "sma_cross", "fast": 2, "slow": 4, "starting_cash": 10000,
            "commission": 0.001, "slippage": 0.002}
    base.update(overrides)
    return base


def run_module(module, *args):
    return subprocess.run([sys.executable, "-m", module, *map(str, args)],
                          env={**os.environ, "PYTHONPATH": str(SRC)}, capture_output=True, text=True,
                          timeout=30, check=False)


def test_pack_captures_parameters_execution_model_trades_and_integrity():
    pack = evidence.simulation_pack(**request())
    plain = api.backtest(**request())
    assert pack["schema"] == "finance.backtest-evidence-pack.v1"
    assert pack["status"] == "recorded" and pack["kind"] == "next_open_simulation"
    assert pack["parameters"]["strategy_parameters"] == {"fast": 2, "slow": 4}
    assert pack["execution_model"] == plain["execution_model"]
    assert pack["metrics"] == plain["result"]["metrics"]
    assert pack["inputs"]["bars_sha256"] == plain["input_sha256"]
    assert pack["trade_count"] == len(pack["trades"]) >= 2
    for trade in pack["trades"]:
        assert trade["signal_date"] < trade["date"]
        assert trade["timing_check"] == "passed"
        assert trade["fill_bar_open"] is not None
    assert pack["timing_check"]["status"] == "passed"
    assert evidence.verify_pack(pack)
    tampered = copy.deepcopy(pack)
    tampered["metrics"]["total_return"] += 0.01
    assert not evidence.verify_pack(tampered)
    assert evidence.simulation_pack(**request()) == pack  # deterministic, no timestamps


def test_pack_keeps_full_trade_list_beyond_tool_tail_limit():
    data = bars(days=0)
    rows, price = [], 100.0
    for i in range(600):
        price *= 1.01 if (i // 3) % 2 == 0 else 0.99
        day = f"{2020 + i // 250}-{1 + (i // 21) % 12:02d}-{1 + i % 21:02d}"
        rows.append((day, price))
    seen, clean = set(), []
    for day, price in rows:
        if day not in seen:
            seen.add(day)
            clean.append({"date": day, "open": price, "high": price * 1.01, "low": price * 0.99, "close": price})
    clean.sort(key=lambda r: r["date"])
    data = {"LONG": clean}
    pack = evidence.simulation_pack(data, "sma_cross", fast=2, slow=5)
    tool = api.backtest(data, "sma_cross", fast=2, slow=5)
    assert len(tool["result"]["trades"]) <= 100
    assert pack["trade_count"] == len(pack["trades"]) > 100
    view = evidence.inline_view(pack, max_trades=50)
    assert len(view["trades"]) == 50 and view["trades_truncated"] is True
    assert view["trade_count"] == pack["trade_count"] and "curve" not in view["equity"]


def test_as_of_and_session_gate_are_recorded():
    data = bars()
    dates = [row["date"] for row in data["TEST"]]
    gated = evidence.simulation_pack(data, as_of="2026-02-06", expected_sessions={"TEST": dates})
    assert gated["status"] == "recorded" and gated["as_of"] == "2026-02-06"
    assert "calendar_sha256" in gated["inputs"] and "session_coverage" in gated
    incomplete = evidence.simulation_pack(data, expected_sessions={"TEST": dates + ["2026-02-20"]})
    assert incomplete["status"] == "not_run" and incomplete["reason"] == "bar_coverage_incomplete"
    assert evidence.verify_pack(incomplete)
    response = server.financial_backtest_evidence_pack(data, expected_sessions={"TEST": dates + ["2026-02-20"]})
    assert response["success"] is False and response["error_code"] == "bar_coverage_incomplete"
    assert response["evidence_pack"]["status"] == "not_run"


def test_mcp_tool_returns_pack_and_markdown_and_rejects_bad_input():
    response = server.financial_backtest_evidence_pack(**request())
    assert response["success"] is True
    pack = response["evidence_pack"]
    assert pack["markdown"].startswith("# Backtest evidence pack")
    assert "| Signal date | Fill date |" in pack["markdown"]
    assert pack["integrity"]["pack_sha256"] in pack["markdown"]
    assert response["provenance"]["trading"] is False
    bad = server.financial_backtest_evidence_pack({"TEST": []})
    assert bad["success"] is False and bad["error_code"] == "invalid_input"


def test_existing_backtest_response_is_unchanged():
    result = server.financial_backtest(**request())
    assert set(result) >= {"success", "simulation", "input_sha256", "result", "output_tail_limit", "execution_model"}
    assert "evidence_pack" not in result


def test_cli_writes_new_pack_directory_and_verifies(tmp_path):
    req = tmp_path / "request.json"
    req.write_text(json.dumps(request()), encoding="utf-8")
    out = tmp_path / "pack"
    proc = run_module("arthera_finance.backtest_evidence", "--request", req, "--output", out)
    assert proc.returncode == 0, proc.stderr
    assert sorted(p.name for p in out.iterdir()) == ["EVIDENCE.md", "backtest-evidence.json", "manifest.json"]
    pack = json.loads((out / "backtest-evidence.json").read_text())
    assert pack == evidence.simulation_pack(**request())
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["pack_sha256"] == pack["integrity"]["pack_sha256"]
    verified = run_module("arthera_finance.backtest_evidence", "--verify", out)
    assert verified.returncode == 0 and json.loads(verified.stdout)["valid"] is True
    again = run_module("arthera_finance.backtest_evidence", "--request", req, "--output", out)
    assert again.returncode == 2  # existing directory is never replaced
    (out / "EVIDENCE.md").write_text("edited\n", encoding="utf-8")
    assert run_module("arthera_finance.backtest_evidence", "--verify", out).returncode == 1


def test_cli_stdout_and_invalid_requests(tmp_path):
    req = tmp_path / "request.json"
    req.write_text(json.dumps(request()), encoding="utf-8")
    proc = run_module("arthera_finance.backtest_evidence", "--request", req)
    assert proc.returncode == 0 and json.loads(proc.stdout)["status"] == "recorded"
    for bad in ({"data": bars(), "extra": 1}, {"strategy": "buy_hold"}, {"data": bars(), "fast": 2.5}, [1]):
        req.write_text(json.dumps(bad), encoding="utf-8")
        failed = run_module("arthera_finance.backtest_evidence", "--request", req)
        assert failed.returncode == 2 and failed.stdout == ""
    assert run_module("arthera_finance.backtest_evidence", "--verify", tmp_path / "missing").returncode == 2


def test_audit_cli_evidence_pack_option(tmp_path):
    plain = run_module("arthera_finance.backtest_audit", "--example", "lookahead", "--fee-bps", "5")
    folder = tmp_path / "audit-pack"
    packed = run_module("arthera_finance.backtest_audit", "--example", "lookahead", "--fee-bps", "5",
                        "--evidence-pack", folder)
    assert packed.returncode == plain.returncode == 1
    assert packed.stdout == plain.stdout  # the audit report itself is unchanged
    pack = json.loads((folder / "backtest-evidence.json").read_text())
    assert pack["kind"] == "close_to_close_audit" and pack["status"] == "failed"
    assert pack["audit_report"] == json.loads(plain.stdout)
    assert evidence.verify_pack(pack)
    assert "point_in_time: failed" in (folder / "EVIDENCE.md").read_text()
    assert evidence.verify_directory(folder)["valid"] is True
    repeat = run_module("arthera_finance.backtest_audit", "--example", "lookahead", "--fee-bps", "5",
                        "--evidence-pack", folder)
    assert repeat.returncode == 2

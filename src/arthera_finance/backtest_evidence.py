"""Traceable, deterministic evidence packs for offline backtests.

Two producers share one pack layout (backtest-evidence.json, EVIDENCE.md and a
manifest.json of SHA-256 hashes, written to a new directory that is never replaced):

* the MCP financial_backtest simulation (next-open fills on caller-supplied OHLC bars),
  with the complete trade list, each trade's signal_date and fill date, and the
  execution_model;
* the offline close-to-close audit CLI, with its point-in-time and cost checks.

Packs contain no timestamps, so identical inputs produce identical bytes. A pack lets a
reader recompute and re-check a simulation; it does not authenticate market data or fills.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import __version__, api

SCHEMA = "finance.backtest-evidence-pack.v1"
MANIFEST_SCHEMA = "finance.backtest-evidence-manifest.v1"
PACK_FILE = "backtest-evidence.json"
MARKDOWN_FILE = "EVIDENCE.md"
MANIFEST_FILE = "manifest.json"
MAX_INLINE_TRADES = 1000
_NOTICE = "Simulation evidence only. Supplied bars and calendars were not independently authenticated."


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _package_sha256() -> str:
    root = Path(__file__).resolve().parent
    names = ("api.py", "backtest_engine.py", "backtest_evidence.py", "performance_stats.py", "session_calendar.py")
    return sha256(canonical({name: sha256((root / name).read_bytes()) for name in names}))


def _trade_audit(trades, bars):
    """Check each fill against the simulator's own next-session rule and supplied bars."""
    sessions = sorted({bar.date for rows in bars.values() for bar in rows})
    following = dict(zip(sessions, sessions[1:]))
    own_dates = {symbol: {bar.date: bar for bar in rows} for symbol, rows in bars.items()}
    violations, rows = [], []
    for index, trade in enumerate(trades):
        signal, fill, symbol = trade.get("signal_date"), trade.get("date"), trade.get("symbol")
        issues = []
        if not isinstance(signal, str) or not isinstance(fill, str):
            issues.append("missing signal_date or fill date")
        else:
            if not signal < fill:
                issues.append("signal_date is not before the fill date")
            if following.get(signal) != fill:
                issues.append("fill date is not the next simulated session after signal_date")
        if symbol not in own_dates or fill not in own_dates.get(symbol, {}):
            issues.append("no supplied bar for this symbol on the fill date")
        if trade.get("side") not in ("buy", "sell"):
            issues.append("unknown side")
        if issues:
            violations.append({"trade_index": index, "symbol": symbol, "issues": issues})
        bar = own_dates.get(symbol, {}).get(fill)
        rows.append({**trade, "fill_bar_open": bar.open if bar is not None else None,
                     "timing_check": "passed" if not issues else "failed"})
    return rows, violations


def simulation_pack(data, strategy="buy_hold", starting_cash=100000, commission=0.0005,
                    slippage=0.0005, fast=10, slow=30, as_of="", expected_sessions=None):
    """Run the financial_backtest simulation and return an untruncated evidence pack."""
    out, bars = api.run_backtest(data, strategy, starting_cash, commission, slippage, fast, slow,
                                 as_of, expected_sessions)
    parameters = {"strategy": strategy, "starting_cash": starting_cash, "commission": commission,
                  "slippage": slippage, "fast": fast, "slow": slow, "as_of": as_of or None,
                  "expected_sessions_supplied": expected_sessions is not None}
    if not out["success"]:
        pack = {"schema": SCHEMA, "kind": "next_open_simulation", "status": "not_run",
                "parameters": parameters, "reason": out.get("error_code"),
                "session_coverage": out.get("session_coverage"), "calendar_sha256": out.get("calendar_sha256"),
                "as_of": out.get("as_of"), "notice": _NOTICE,
                "limitations": ["The simulation was not run because the bars did not match the supplied calendar."]}
        return _seal(pack)
    result = out["result"]
    parameters["strategy_parameters"] = {"fast": fast, "slow": slow} if strategy == "sma_cross" else {"weight": 1.0}
    parameters["starting_cash"] = result["starting_cash"]
    parameters["commission"] = out["execution_model"]["commission_rate"]
    parameters["slippage"] = out["execution_model"]["slippage_rate"]
    trades, violations = _trade_audit(result["trades"], bars)
    curve = result["equity_curve"]
    inputs = {
        "bars_sha256": out["input_sha256"],
        "bars_by_symbol": {symbol: {"count": len(rows), "first_date": rows[0].date, "last_date": rows[-1].date}
                           for symbol, rows in bars.items()},
        "package_modules_sha256": _package_sha256(),
        "service_version": __version__,
    }
    if "calendar_sha256" in out:
        inputs["calendar_sha256"] = out["calendar_sha256"]
    pack = {
        "schema": SCHEMA, "kind": "next_open_simulation",
        "status": "timing_check_failed" if violations else "recorded",
        "parameters": parameters,
        "execution_model": out["execution_model"],
        "symbols": result["symbols"],
        "inputs": inputs,
        "metrics": result["metrics"],
        "benchmark": result["benchmark"],
        "equity": {"points": len(curve), "first": curve[0] if curve else None, "last": curve[-1] if curve else None,
                   "equity_curve_sha256": sha256(canonical(curve)), "curve": curve},
        "trades": trades,
        "trade_count": len(trades),
        "trades_sha256": sha256(canonical(result["trades"])),
        "timing_check": {
            "rule": "Each fill must occur on the next simulated session after its signal_date, on a supplied bar.",
            "status": "failed" if violations else "passed",
            "violation_count": len(violations), "violations": violations[:20],
        },
        "notice": _NOTICE,
        "limitations": [
            "Timing checks cover the simulator's own decisions, not market executions or data publication times.",
            "Commission and slippage are modeled rates, not verified trading costs.",
            "Past simulated performance does not predict future results.",
        ],
    }
    if "as_of" in out:
        pack["as_of"] = out["as_of"]
    if "session_coverage" in out:
        pack["session_coverage"] = out["session_coverage"]
        pack["limitations"].append("Coverage is relative to caller-supplied calendars, not independently verified.")
    return _seal(pack)


def audit_pack(report):
    """Wrap an offline close-to-close audit report in the same pack layout."""
    pack = {
        "schema": SCHEMA, "kind": "close_to_close_audit",
        "status": report.get("status", "unverifiable"),
        "audit_report": report,
        "audit_report_sha256": sha256(canonical(report)),
        "inputs": dict(report.get("inputs") or {}),
        "notice": _NOTICE,
        "limitations": [
            "The close-to-close audit differs from the next-open MCP simulation; returns are not directly comparable.",
            "A pass is not proof that a strategy is causal unless its trace or declared lineage is reliable.",
        ],
    }
    return _seal(pack)


def _seal(pack):
    body = {k: v for k, v in pack.items() if k != "integrity"}
    sealed = dict(body)
    sealed["integrity"] = {"algorithm": "sha256", "canonical_form": "sorted keys, compact separators, UTF-8",
                           "pack_sha256": sha256(canonical(body))}
    return sealed


def verify_pack(pack) -> bool:
    """Recompute the pack hash; True only if it matches the recorded integrity value."""
    if not isinstance(pack, dict) or not isinstance(pack.get("integrity"), dict):
        return False
    body = {k: v for k, v in pack.items() if k != "integrity"}
    return pack["integrity"].get("pack_sha256") == sha256(canonical(body))


def inline_view(pack, max_trades=MAX_INLINE_TRADES):
    """Bound an MCP response: keep hashes of the full series and cap listed trades."""
    view = dict(pack)
    if "trades" in view:
        view["trades_truncated"] = len(view["trades"]) > max_trades
        view["trades"] = view["trades"][:max_trades]
    equity = view.get("equity")
    if isinstance(equity, dict):
        view["equity"] = {k: v for k, v in equity.items() if k != "curve"}
    view["markdown"] = markdown(pack)
    return view


def _cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def markdown(pack) -> str:
    lines = ["# Backtest evidence pack", "", _NOTICE, ""]
    lines += [f"- Schema: {pack['schema']}", f"- Kind: {pack['kind']}", f"- Status: {pack['status']}"]
    if pack["kind"] == "next_open_simulation" and pack["status"] != "not_run":
        lines += ["", "## Strategy parameters", ""]
        lines += [f"- {key}: {_cell(json.dumps(value, sort_keys=True) if isinstance(value, dict) else value)}"
                  for key, value in pack["parameters"].items()]
        lines += ["", "## Execution model", ""]
        lines += [f"- {key}: {_cell(value)}" for key, value in pack["execution_model"].items()]
        lines += ["", "## Risk and return metrics", "", "| Metric | Value |", "| --- | --- |"]
        lines += [f"| {key} | {_cell(value)} |" for key, value in pack["metrics"].items()]
        lines += [f"| benchmark_total_return | {_cell(pack['benchmark'].get('total_return'))} |"]
        timing = pack["timing_check"]
        lines += ["", "## Trade audit trail", "",
                  f"Timing check: {timing['status']} ({timing['violation_count']} violations). {timing['rule']}", "",
                  "| # | Signal date | Fill date | Symbol | Side | Qty | Fill price | Fee | Check |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for index, trade in enumerate(pack["trades"]):
            lines.append("| " + " | ".join(_cell(v) for v in (
                index, trade.get("signal_date"), trade.get("date"), trade.get("symbol"), trade.get("side"),
                trade.get("qty"), trade.get("price"), trade.get("fee"), trade.get("timing_check"))) + " |")
        if not pack["trades"]:
            lines.append("| - | - | - | - | - | - | - | - | no trades |")
        lines += ["", "## Integrity", "",
                  f"- Bars input SHA-256: {pack['inputs']['bars_sha256']}",
                  f"- Equity curve SHA-256: {pack['equity']['equity_curve_sha256']}",
                  f"- Trades SHA-256: {pack['trades_sha256']}"]
    elif pack["kind"] == "close_to_close_audit":
        report = pack["audit_report"]
        lines += ["", "## Audit report", "", f"- Audit schema: {report.get('schema')}"]
        for name, check in (report.get("checks") or {}).items():
            lines.append(f"- {name}: {check.get('status')}")
        for key, value in (report.get("metrics") or {}).items():
            lines.append(f"- {key}: {_cell(value)}")
        if report.get("reason"):
            lines.append(f"- Reason: {_cell(report['reason'])}")
        lines += ["", "## Integrity", "", f"- Audit report SHA-256: {pack['audit_report_sha256']}"]
    else:
        lines += ["", f"- Reason: {_cell(pack.get('reason'))}"]
    lines += [f"- Pack SHA-256: {pack['integrity']['pack_sha256']}", "", "## Limitations", ""]
    lines += [f"- {item}" for item in pack.get("limitations", [])]
    return "\n".join(lines) + "\n"


def write_pack(output, pack) -> dict:
    """Write JSON, Markdown and manifest into a new directory; never replace existing files."""
    output = Path(output)
    output.mkdir(mode=0o700, exist_ok=False)
    files = {
        PACK_FILE: json.dumps(pack, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        MARKDOWN_FILE: markdown(pack),
    }
    for name, text in files.items():
        with (output / name).open("x", encoding="utf-8", newline="\n") as dest:
            dest.write(text)
    manifest = {"schema": MANIFEST_SCHEMA,
                "files": {name: sha256((output / name).read_bytes()) for name in sorted(files)},
                "pack_sha256": pack["integrity"]["pack_sha256"]}
    with (output / MANIFEST_FILE).open("x", encoding="utf-8", newline="\n") as dest:
        dest.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def verify_directory(folder) -> dict:
    """Check manifest hashes and the pack's own integrity hash."""
    folder = Path(folder)
    manifest = json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8"))
    files = {name: sha256((folder / name).read_bytes()) == digest for name, digest in manifest["files"].items()}
    pack = json.loads((folder / PACK_FILE).read_text(encoding="utf-8"))
    recorded = pack.get("integrity", {}).get("pack_sha256") if isinstance(pack.get("integrity"), dict) else None
    matches = manifest.get("pack_sha256") == recorded
    return {"files": files, "pack_integrity": verify_pack(pack), "manifest_matches_pack": matches,
            "valid": bool(files) and all(files.values()) and verify_pack(pack) and matches}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Export or verify a traceable evidence pack for an offline backtest simulation.")
    parser.add_argument("--request", type=Path,
                        help="JSON object with the financial_backtest arguments (data, strategy, ...).")
    parser.add_argument("--output", type=Path, help="New output directory; otherwise print the pack JSON.")
    parser.add_argument("--verify", type=Path, help="Verify an existing pack directory instead of exporting.")
    args = parser.parse_args(argv)
    if args.verify is not None:
        if args.request is not None or args.output is not None:
            parser.error("--verify cannot be combined with export options")
        try:
            result = verify_directory(args.verify)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            print(json.dumps({"valid": False, "reason": type(err).__name__}))
            return 2
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["valid"] else 1
    if args.request is None:
        parser.error("Use --request to export, or --verify to check a pack directory.")
    allowed = {"data", "strategy", "starting_cash", "commission", "slippage", "fast", "slow", "as_of",
               "expected_sessions"}
    try:
        with args.request.open("rb") as source:
            raw = source.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("Request exceeds 4 MiB")
        request = json.loads(raw)
        if not isinstance(request, dict) or "data" not in request or set(request) - allowed:
            raise ValueError("Request must be an object with data and only financial_backtest arguments")
        for key in ("fast", "slow"):
            if key in request and type(request[key]) is not int:
                raise ValueError(f"{key} must be an integer")
        pack = simulation_pack(**request)
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as err:
        reason = str(err) if isinstance(err, ValueError) and not isinstance(err, json.JSONDecodeError) else type(err).__name__
        print(f"Could not build an evidence pack: {reason}", file=sys.stderr)
        return 2
    if args.output is None:
        sys.stdout.write(json.dumps(pack, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        try:
            write_pack(args.output, pack)
        except OSError as err:
            print(f"Could not write a new evidence pack: {err.strerror}", file=sys.stderr)
            return 2
    return 0 if pack["status"] == "recorded" else 1


if __name__ == "__main__":
    sys.exit(main())

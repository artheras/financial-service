import hashlib
import json

import pytest

from arthera_finance.memo_demo import fixture
from arthera_finance.review_cli import main, successful_aria_turn, verify_bundle

DATE_ARGS = ["--cik", "1", "--period-end", "2024-12-31", "--as-of", "2025-03-01", "--claim", "68.00"]


def test_synthetic_review_is_reproducible_and_does_not_overwrite(tmp_path):
    output = tmp_path / "result"
    args = ["--demo", "--json-only", "--output", str(output)]
    main(args)
    result = verify_bundle(output, False)
    assert result["source"] == "synthetic fixture"
    assert (result["verified_margin_pct"], result["difference_pp"]) == ("74.99", "6.99")
    assert result["filing"]["filed"] == "2025-02-20"
    with pytest.raises(SystemExit) as err:
        main(args)
    assert err.value.code == 1
    assert verify_bundle(output, False) == result
    (output / "SUMMARY.md").write_text("altered", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        verify_bundle(output, False)


def test_imports_raw_company_facts_and_abstains_when_missing(tmp_path):
    facts = fixture()
    del facts["facts"]["us-gaap"]["GrossProfit"]
    raw = json.dumps(facts, indent=4).encode()
    source = tmp_path / "facts.json"
    source.write_bytes(raw)
    output = tmp_path / "result"
    main(["--facts", str(source), *DATE_ARGS, "--json-only", "--output", str(output)])
    result = verify_bundle(output, False)
    assert result["source_file_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["status"] == "not_verifiable"
    assert result["verified_margin_pct"] is None and result["difference_pp"] is None
    assert "No calculated margin or difference" in (output / "SUMMARY.md").read_text()


def test_malformed_input_creates_no_output(tmp_path):
    source = tmp_path / "bad.json"
    source.write_text("not JSON")
    output = tmp_path / "result"
    with pytest.raises(SystemExit):
        main(["--facts", str(source), *DATE_ARGS, "--output", str(output)])
    assert not output.exists()


def test_read_only_turn_receipt_requires_expected_tool_once_with_no_arguments():
    tool = "mcp__localfinance__work_build_finance_report"
    events = [
        {"type": "tool.started", "tool": tool, "params": {}},
        {"type": "tool.completed", "tool": tool, "success": True},
        {"type": "turn.completed", "status": "ok"},
    ]
    assert successful_aria_turn(map(json.dumps, events))
    assert not successful_aria_turn(map(json.dumps, events[2:]))
    assert not successful_aria_turn(map(json.dumps, [*events, events[0]]))
    events[0]["params"] = {"output": "/unexpected"}
    assert not successful_aria_turn(map(json.dumps, events))


def test_failed_aria_turn_never_publishes_report(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from arthera_finance import review_cli

    native = tmp_path / "aria-native"
    native.touch()
    output = tmp_path / "review"
    request = dict(facts=fixture(), expected_cik="1", period_end="2024-12-31",
                   as_of="2025-03-01", claimed_margin_pct="68.00")

    def fake_run(command, **options):
        assert command[-2:] == ["--allow-tools", review_cli._ARIA_TOOL]
        assert command[command.index("--url") + 1] == "http://127.0.0.1:12121"
        assert options["cwd"].name == "workspace"
        assert not output.exists()
        options["stdout"].write('{"type":"turn.completed","status":"ok"}\n')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(review_cli.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="single expected tool call"):
        review_cli.run_aria(native, "custom:user", 12121, request, output,
                            synthetic=True, source_hash=None, office=True)
    assert not output.exists()

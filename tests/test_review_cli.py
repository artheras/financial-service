import asyncio
import hashlib
import json
from pathlib import Path
import sys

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


def test_turn_receipt_only_accepts_completed_pairs_for_one_exact_tool():
    tool = "mcp__localfinance__work_build_finance_report"
    begin = {"type": "turn.started"}
    start = {"type": "tool.started", "tool": tool, "params": {}}
    done = {"type": "tool.completed", "tool": tool, "success": True}
    end = {"type": "turn.completed", "status": "ok", "success": True}

    def accepts(*events):
        return successful_aria_turn(json.dumps({"turn_id": "headless", **e}) for e in events)

    assert accepts(begin, start, done, end)
    assert accepts(begin, start, done, start, done, end)
    assert not accepts(begin, end)
    assert not accepts(start, done, end)
    assert not accepts(begin, begin, start, done, end)
    assert not accepts(begin, done, start, end)
    assert not accepts(begin, start, done, start, end)
    assert not accepts(begin, start, start, done, done, end)
    assert not accepts(begin, start, done, end, start, done)
    assert not accepts(begin, start, done, end, end)
    assert not accepts(begin, start, done, start, {**done, "success": False}, end)
    assert not accepts(begin, start, done, start, {**done, "error": "worker error"}, end)
    assert not accepts(begin, start, done, {**end, "success": False})
    assert not accepts(begin, start, done, {**end, "status": "cancelled"})
    assert not accepts(begin, {**start, "params": {"output": "/unexpected"}}, done, end)
    assert not accepts(begin, {**start, "tool": "other"}, done, end)
    assert not accepts(begin, start, {**done, "tool": "other"}, end)
    assert not accepts(begin, start, {**done, "turn_id": "different"}, end)
    assert not successful_aria_turn(["[]"])
    assert not successful_aria_turn(["{unfinished"])


def test_report_stages_once_for_simultaneous_and_repeated_calls(tmp_path, monkeypatch):
    from arthera_finance import review_cli

    calls = []

    async def fake_create(request, output, **options):
        calls.append((request, options))
        await asyncio.sleep(0)
        output.mkdir()
        return {"status": "verified"}

    monkeypatch.setattr(review_cli, "create_review", fake_create)
    worker = review_cli._StagedReport({"fixed": True}, tmp_path / "staged", {"office": False})

    async def check():
        a, b = await asyncio.gather(worker.run(), worker.run())
        assert a == b == {"ok": True, "status": "verified", "manifest": "manifest.json"}
        a["ok"] = False
        assert await worker.run() == b

    asyncio.run(check())
    assert calls == [({"fixed": True}, {"office": False})]


@pytest.mark.parametrize("error", [OSError("partial write"), asyncio.CancelledError()])
def test_partial_or_cancelled_staging_is_never_retried(tmp_path, monkeypatch, error):
    from arthera_finance import review_cli

    attempts = []
    staged = tmp_path / "staged"

    async def fake_create(request, output, **options):
        attempts.append(output)
        output.mkdir()
        raise error

    monkeypatch.setattr(review_cli, "create_review", fake_create)
    worker = review_cli._StagedReport({}, staged, {"office": False})

    async def check():
        with pytest.raises(asyncio.CancelledError if isinstance(error, asyncio.CancelledError)
                           else RuntimeError):
            await worker.run()
        with pytest.raises(RuntimeError, match="start a new review"):
            await worker.run()

    asyncio.run(check())
    assert attempts == [staged]
    assert list(staged.iterdir()) == []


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
    with pytest.raises(ValueError, match="expected report tool safely"):
        review_cli.run_aria(native, "custom:user", 12121, request, output,
                            synthetic=True, source_hash=None, office=True)
    assert not output.exists()


def test_mcp_stdio_replays_same_receipt_and_exposes_worker_failure(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    source = Path(__file__).resolve().parents[1] / "src"
    staged = tmp_path / "staged"
    config = tmp_path / "request.json"
    config.write_text(json.dumps({
        "output": str(staged), "synthetic": True, "office": False, "request": {
            "facts": fixture(), "expected_cik": "1", "period_end": "2024-12-31",
            "as_of": "2025-03-01", "claimed_margin_pct": "68.00",
        },
    }), encoding="utf-8")
    code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
            "from arthera_finance.review_cli import serve; serve(Path(sys.argv[2]))")
    params = StdioServerParameters(command=sys.executable, args=["-c", code, str(source), str(config)])
    tool = "work_build_finance_report"

    async def check():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            assert (await client.call_tool(tool, {"_unexpected": "fixture"})).isError
            assert not staged.exists()
            first = await client.call_tool(tool, {})
            assert not first.isError
            assert verify_bundle(staged, False)["verified_margin_pct"] == "74.99"
            files = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in staged.iterdir()}
            assert (await client.call_tool(tool, {"output": "unexpected"})).isError
            replay = await client.call_tool(tool, {})
            assert not replay.isError and replay.content == first.content
            assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in staged.iterdir()} == files

        # A fresh process cannot adopt or overwrite an already-existing stage.
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            assert (await client.call_tool(tool, {})).isError
            assert (await client.call_tool(tool, {})).isError
        assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in staged.iterdir()} == files

    asyncio.run(check())

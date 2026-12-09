import hashlib
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from arthera_finance import api, server


def data():
    def bar(day, value):
        return {"date": day, "open": value, "high": value, "low": value, "close": value}

    return {"TEST": [bar("2025-07-03", 100), bar("2025-07-08", 102), bar("2025-07-09", 103)]}


def test_missing_or_unexpected_session_keeps_backtest_engine_from_running(monkeypatch):
    def no_simulation(*args, **kwargs):
        raise AssertionError("Incomplete session coverage must not reach the simulator")

    monkeypatch.setattr(api, "BacktestEngine", no_simulation)
    dates = {"TEST": ["2025-07-03", "2025-07-07", "2025-07-08"]}
    result = server.financial_backtest(data(), expected_sessions=dates)
    assert result["success"] is False and result["error_code"] == "bar_coverage_incomplete"
    assert "result" not in result
    coverage = result["session_coverage"]["TEST"]
    assert coverage["missing_sessions"] == ["2025-07-07"]
    assert coverage["unexpected_sessions"] == ["2025-07-09"]
    assert result["calendar_sha256"] == hashlib.sha256(api.bounded_json(dates)).hexdigest()


def test_backtest_compares_the_same_as_of_window_and_preserves_legacy_mode():
    bars = data()
    dates = {"TEST": ["2025-07-03", "2025-07-08", "2025-07-10"]}
    legacy = server.financial_backtest(bars, as_of="2025-07-08")
    assert legacy["success"] and "session_coverage" not in legacy
    reviewed = server.financial_backtest(bars, as_of="2025-07-08", expected_sessions=dates)
    assert reviewed["success"] and reviewed["session_coverage"]["TEST"]["matched_session_count"] == 2
    assert reviewed["result"] == legacy["result"]
    assert reviewed["input_sha256"] == legacy["input_sha256"]


def test_backtest_rejects_incomplete_or_invalid_calendar_mapping():
    for calendar in ({}, {"OTHERS": ["2025-07-03"]}, {"TEST": ["2025-07-03", "2025-07-03"]},
                     {"TEST": ["2025-07-33"]}):
        assert server.financial_backtest(data(), expected_sessions=calendar)["error_code"] == "invalid_input"


async def test_backtest_session_calendar_is_available_on_actual_stdio_mcp():
    params = StdioServerParameters(command=sys.executable, args=["-I", "-m", "arthera_finance.server"],
                                   env={"FINANCIAL_SERVICE_NETWORK": "0"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("financial_backtest", {
                "data": data(), "expected_sessions": {"TEST": ["2025-07-03", "2025-07-08", "2025-07-09"]},
            })
            assert not result.isError
            report = result.structuredContent or json.loads(result.content[0].text)
            assert report["success"] and report["simulation"] is True
            assert report["session_coverage"]["TEST"]["matched_session_count"] == 3

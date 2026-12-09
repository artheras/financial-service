"""Synthetic OHLCV quality tests for the public MCP tool."""
from arthera_finance.server import financial_ohlcv_quality_audit as audit


def test_calendar_distinguishes_real_missing_sessions_from_holiday_weekends():
    bars = [
        {"date": "2025-07-03", "close": 100},
        {"date": "2025-07-08", "close": 102},
        {"date": "2025-07-09", "close": 103},
    ]
    expected = ["2025-07-03", "2025-07-07", "2025-07-08", "2025-07-10"]
    result = audit(bars, expected_sessions=expected)
    assert result["success"]
    assert result["calendar"] == {
        "mode": "caller-supplied",
        "expected_session_count": 4,
        "matched_session_count": 2,
        "missing_session_count": 2,
        "missing_sessions": ["2025-07-07", "2025-07-10"],
        "unexpected_session_count": 1,
        "unexpected_sessions": ["2025-07-09"],
    }
    assert result["quality_score"] < 100
    assert result["real_gap_days"] == 0
    assert result["gaps"] == []
    assert result["provenance"]["market_quote"] is False


def test_quality_reports_nonpositive_partial_bar_and_invalid_order_without_sorting():
    bars = [
        {"date": "2025-07-08", "open": 0, "high": 20, "close": 100},
        {"date": "2025-07-07", "low": 200, "close": 100},
        {"date": "2025-07-08", "high": -1, "close": 0},
        {"date": "2025-02-30", "close": 90},
    ]
    result = audit(bars)
    assert result["success"]
    pairs = {(item["type"], item["column"]) for item in result["issues"]}
    assert {("nonpositive_price", "open"), ("nonpositive_price", "high"),
            ("nonpositive_price", "close"), ("invalid_ohlcv", "high"),
            ("invalid_ohlcv", "low"), ("out_of_order_date", "date"),
            ("duplicate_date", "date"), ("invalid_date", "date")} <= pairs


def test_calendar_validation_and_close_only_backwards_compatibility():
    undated = [{"close": 100}]
    for invalid in ([], ["2025-07-03", "2025-07-03"], ["2025-07-08", "2025-07-03"], ["2025-02-30"]):
        assert audit(undated, expected_sessions=invalid)["error_code"] == "invalid_input"
    assert audit(undated)["quality_score"] == 100
    calendar = audit(undated, expected_sessions=["2025-07-03"])
    assert calendar["issues"][0]["type"] == "missing_date"
    assert calendar["calendar"]["missing_session_count"] == 1


async def test_calendar_contract_end_to_end_over_mcp_stdio():
    import json
    from pathlib import Path
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    source = Path(__file__).resolve().parents[1] / "src"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "arthera_finance.server"],
        env={"FINANCIAL_SERVICE_NETWORK": "0", "PYTHONPATH": str(source)},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("financial_ohlcv_quality_audit", {
                "bars": [{"date": "2025-07-03", "close": 100}, {"date": "2025-07-08", "close": 102}],
                "expected_sessions": ["2025-07-03", "2025-07-07", "2025-07-08"],
            })
            assert not result.isError
            response = json.loads(result.content[0].text)
            assert response["calendar"]["missing_sessions"] == ["2025-07-07"]
            assert response["issue_count"] == 0
            assert response["provenance"]["source"] == "caller-supplied bars"

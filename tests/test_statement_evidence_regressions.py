"""Exercise the MCP tools using synthetic sources only."""
from arthera_finance import sec_statements, server, statements


def test_historical_statement_cannot_fall_back_to_unversioned_yahoo(monkeypatch):
    monkeypatch.setenv("FINANCIAL_SERVICE_NETWORK", "1")

    def no_filing(symbol, *, as_of):
        raise sec_statements.SECError("sec_no_aligned_annual_statements")

    calls = []

    def yahoo(symbol, **kwargs):
        calls.append(symbol)
        return {"revenue": 1000, "gross_profit": 749.9}, {}, "2024-12-31"

    monkeypatch.setattr(sec_statements, "fetch_annual_statements", no_filing)
    monkeypatch.setattr(statements, "_fetch_yahoo_statements", yahoo)
    result = server.financial_analyze_statements("TEST", as_of="2025-01-01")
    assert result["success"] is False
    assert calls == []
    assert result["error_code"] == "sec_no_aligned_annual_statements"
    assert "data" not in result


def test_only_the_quote_tool_labels_its_response_as_a_quote(monkeypatch):
    monkeypatch.setattr(server.api, "market_fundamentals", lambda symbol: {
        "success": True, "source": "synthetic provider",
    })
    monkeypatch.setattr(server.api, "market_quote", lambda symbol: {
        "success": True, "source": "synthetic provider",
    })
    assert not server.financial_fundamentals("TEST")["provenance"]["market_quote"]
    assert server.financial_quote("TEST")["provenance"]["market_quote"]


def test_supplied_statements_do_not_treat_requested_date_as_filing_proof():
    result = server.financial_analyze_statements(financials={
        "income_statement": {"revenue": 1000, "gross_profit": 749.9},
    }, as_of="2025-01-01")
    assert result["success"] is True
    assert result["data"]["gross_margin_pct"] == 74.99
    assert result["data"]["period"] is None
    assert result["provenance"]["source"] == "caller-supplied statements"
    assert result["provenance"]["as_of"] is None
    assert any("unverified" in item for item in result["data"]["limitations"])


async def test_supplied_margin_provenance_through_real_mcp_stdio():
    """Wire-level acceptance: the ratio is reproducible but not a quote."""
    import json
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable,
                                   args=["-m", "arthera_finance.server"],
                                   env={"FINANCIAL_SERVICE_NETWORK": "0"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.call_tool("financial_analyze_statements", {
                "financials": {"income_statement": {"revenue": 1000, "gross_profit": 749.9}},
                "as_of": "2025-01-01",
            })
            assert not res.isError
            out = json.loads(res.content[0].text)
            assert out["data"]["gross_margin_pct"] == 74.99
            assert out["data"]["as_of"] == "2025-01-01"
            assert out["provenance"] == {
                "source": "caller-supplied statements",
                "as_of": None,
                "stale": False,
                "verified": True,
                "market_quote": False,
                "trading": False,
            }

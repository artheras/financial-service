import json
import os
from pathlib import Path
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from arthera_finance import api


def bars():
    return {"TEST": [{"date": f"2026-01-0{i}", "open": price, "high": price,
                       "low": price, "close": price} for i, price in enumerate([10, 10, 12], 1)]}


def test_migrated_engine_preserves_hand_computed_next_open_result():
    result = api.backtest(bars(), starting_cash=1000, commission=0, slippage=0)
    assert result["simulation"] is True
    assert result["result"]["metrics"]["total_return"] == pytest.approx(0.2)
    assert result["result"]["trades"][0]["date"] == "2026-01-02"
    assert len(result["input_sha256"]) == 64


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), -1, "10"])
def test_invalid_equity_never_becomes_a_metric(bad):
    with pytest.raises(ValueError):
        api.risk_metrics([100, bad])


def test_dates_prices_and_fees_validated():
    values = bars()
    values["TEST"][1]["date"] = values["TEST"][0]["date"]
    with pytest.raises(ValueError):
        api.backtest(values)
    with pytest.raises(ValueError):
        api.backtest(bars(), commission=-1)


def test_network_setting_is_owned_by_host():
    result = api.analyze_statements("TEST", {"network_enabled": True})
    assert not result["success"]
    assert result["error_code"] == "network_disabled"
    assert api.market_history("AAPL")["error_code"] == "network_disabled"


async def test_real_standard_mcp_stdio_session():
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, FINANCIAL_SERVICE_NETWORK="0",
               PYTHONPATH=os.pathsep.join([str(root / "src"), os.environ.get("PYTHONPATH", "")]))
    params = StdioServerParameters(command=sys.executable, args=["-m", "arthera_finance.server"], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            names = {tool.name for tool in tools}
            assert names == {"financial_service_info", "financial_analyze_statements",
                             "financial_parse_sec_facts", "financial_verify_memo_margin", "financial_risk_metrics",
                             "financial_backtest", "financial_screen_companies", "financial_backtest_evidence_pack", "financial_market_history", "financial_broker_connections",
                             "financial_broker_account", "financial_broker_positions", "financial_broker_orders",
                             "financial_quote", "financial_fundamentals", "financial_datasource_status",
                             "financial_macro_series", "financial_us_macro", "financial_cn_macro",
                             "financial_central_bank_rates", "financial_technical_factors",
                             "financial_optimize_weights", "financial_quality_scores", "financial_options_chain",
                             "financial_crypto_fear_greed", "financial_funding_rates", "financial_sector_performance",
                             "financial_northbound_flow", "financial_limit_up_pool", "financial_screen_ashare",
                             "financial_market_indices", "financial_ashare_history", "financial_crypto_ohlcv",
                             "financial_news", "financial_futures_snapshot", "financial_treasury_yields",
                             "financial_ichimoku", "financial_walk_forward", "financial_peer_comparison",
                             "financial_resolve_symbol", "financial_correlation_matrix", "financial_stat_arb",
                             "financial_portfolio_backtest", "financial_ohlcv_quality_audit",
                             "financial_pretrade_risk_check", "financial_dcf_valuation",
                             "financial_due_diligence_red_flags", "financial_sec_filing_monitor",
                             "financial_industry_kpis"}
            assert all(tool.annotations.readOnlyHint for tool in tools)
            result = await session.call_tool("financial_analyze_statements", {
                "financials": {"income_statement": {"revenue": 1000, "net_income": 100}}})
            data = json.loads(result.content[0].text)
            assert data["success"] and data["data"]["net_margin_pct"] == 10
            result = await session.call_tool("financial_backtest", {
                "data": bars(), "starting_cash": 1000, "commission": 0, "slippage": 0})
            assert json.loads(result.content[0].text)["result"]["metrics"]["total_return"] == pytest.approx(0.2)
            result = await session.call_tool("financial_market_history", {"symbol": "AAPL"})
            assert json.loads(result.content[0].text)["error_code"] == "network_disabled"
            result = await session.call_tool("financial_risk_metrics", {"equity": [100, True]})
            assert result.isError


async def test_real_mcp_broker_queries_use_only_host_profiles(tmp_path):
    profile = tmp_path / "brokers.json"
    profile.write_text(json.dumps({"brokers": [{"id": "mine", "type": "paper", "starting_cash": 1234}]}))
    profile.chmod(0o600)
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, FINANCIAL_SERVICE_NETWORK="0", FINANCIAL_SERVICE_BROKERS_ENABLED="1",
               FINANCIAL_SERVICE_HOME=str(tmp_path),
               PYTHONPATH=os.pathsep.join([str(root / "src"), os.environ.get("PYTHONPATH", "")]))
    params = StdioServerParameters(command=sys.executable, args=["-m", "arthera_finance.server"], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("financial_broker_connections", {})
            assert json.loads(result.content[0].text)["connections"][0]["connection_id"] == "mine"
            result = await session.call_tool("financial_broker_account", {"connection_id": "mine"})
            data = json.loads(result.content[0].text)
            assert data["success"] and data["simulation"] and data["data"]["cash"] == 1234
            for name in ("financial_broker_positions", "financial_broker_orders"):
                result = await session.call_tool(name, {"connection_id": "mine"})
                assert json.loads(result.content[0].text)["data"] == []
            result = await session.call_tool("financial_broker_account", {"connection_id": "other-user"})
            assert json.loads(result.content[0].text)["error_code"] == "connection_unavailable"


def test_streamable_http_bearer_auth_and_non_loopback_guard():
    import asyncio
    import pytest
    from arthera_finance.server import _wrap_bearer_auth, main as server_main

    with pytest.raises(SystemExit):
        server_main(["--transport", "streamable-http", "--host", "0.0.0.0"])

    async def dummy_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = _wrap_bearer_auth(dummy_app, "fin-secret")

    async def _call(auth_header: str | None) -> int:
        statuses = []

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(msg):
            if msg["type"] == "http.response.start":
                statuses.append(msg["status"])

        headers = [(b"authorization", auth_header.encode())] if auth_header else []
        await wrapped({"type": "http", "headers": headers}, receive, send)
        return statuses[0]

    assert asyncio.run(_call(None)) == 401
    assert asyncio.run(_call("Bearer wrong")) == 401
    assert asyncio.run(_call("Bearer fin-secret")) == 200


def test_tool_result_carries_provenance_and_is_not_a_market_quote():
    from arthera_finance.server import financial_risk_metrics

    result = financial_risk_metrics([100, 101, 99, 103])
    provenance = result["provenance"]
    assert result["success"] is True
    assert provenance["source"] == "caller-supplied equity"
    assert provenance["market_quote"] is False
    assert provenance["verified"] is True
    assert provenance["trading"] is False
    assert provenance["stale"] is False

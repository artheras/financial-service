"""Offline multi-market screener behaviour, provenance and input validation."""
import json

import pytest

from arthera_finance import screener, server


def universe():
    return [
        {"symbol": "AAA", "name": "Alpha", "market": "us", "sector": "Tech", "market_cap_currency": "USD",
         "source": "Annual report FY2025",
         "metrics": {"pe": 18, "pb": {"value": 3.1, "source": "Exchange close", "as_of": "2026-01-02",
                                      "url": "https://example.invalid/aaa"},
                     "ev_ebitda": 11, "roe_pct": 25, "net_margin_pct": 20, "revenue_growth_pct": 12,
                     "debt_to_equity": 0.4, "market_cap": 5e10}},
        {"symbol": "0700.HK", "market": "HK", "sector": "Tech", "market_cap_currency": "HKD",
         "metrics": {"pe": 15, "pb": 3.5, "roe_pct": 20, "market_cap": 4e12}},
        {"symbol": "BBB", "market": "US", "sector": "tech", "market_cap_currency": "USD",
         "metrics": {"pe": 40, "roe_pct": 30, "market_cap": 2e10}},
        {"symbol": "CCC", "market": "CN", "sector": "Banks", "metrics": {"pb": 0.6, "market_cap": 1e12}},
        {"symbol": "DDD", "market": "GLOBAL", "sector": "Energy",
         "metrics": {"pe": 9, "debt_to_equity": 1.8}},
    ]


def symbols(result):
    return [row["symbol"] for row in result["results"]]


def test_filters_rank_reasons_and_metric_provenance():
    result = screener.screen_companies(universe(), {"markets": ["US", "HK"], "pe_max": 30, "roe_pct_min": 15},
                                       include_excluded=True)
    assert result["success"] and result["schema"] == "finance.company-screen.v1"
    assert symbols(result) == ["0700.HK", "AAA"]
    assert (result["matched"], result["excluded"], result["universe_size"]) == (2, 3, 5)
    alpha = result["results"][1]
    assert alpha["rank"] == 2 and alpha["market"] == "US"
    assert alpha["metrics"]["pe"] == {"value": 18.0, "source": "Annual report FY2025"}
    assert alpha["metrics"]["pb"] == {"value": 3.1, "source": "Exchange close", "as_of": "2026-01-02",
                                      "url": "https://example.invalid/aaa"}
    assert alpha["filter_pass_reasons"] == [
        "market US is in markets ['HK', 'US']",
        "pe 18 <= pe_max 30 (source: Annual report FY2025)",
        "roe_pct 25 >= roe_pct_min 15 (source: Annual report FY2025)",
    ]
    excluded = {row["symbol"]: row["failed_reasons"] for row in result["excluded_records"]}
    assert excluded["BBB"] == ["pe 40 > pe_max 30 (source: caller-supplied record)"]
    assert "pe missing; cannot apply its filter" in excluded["CCC"]
    assert "market CN is not in markets ['HK', 'US']" in excluded["CCC"]
    assert any("without FX conversion" in item for item in result["limitations"])
    json.dumps(result, allow_nan=False)


def test_missing_metric_is_never_filled_and_unranked_matches_go_last():
    result = screener.screen_companies(universe(), {"pe_max": 20}, rank_by="market_cap")
    assert symbols(result) == ["0700.HK", "AAA", "DDD"]
    assert result["results"][-1]["rank_note"].startswith("market_cap missing")
    assert "CCC" not in symbols(result)  # no PE: excluded rather than assumed
    by_symbol = screener.screen_companies(universe(), rank_by="symbol", rank_order="asc")
    assert symbols(by_symbol) == ["CCC", "DDD", "0700.HK", "AAA", "BBB"]
    assert by_symbol["results"][0]["filter_pass_reasons"] == ["no filters supplied; record kept as given"]


def test_default_rank_order_depends_on_metric_and_limit_applies():
    assert screener.screen_companies(universe(), rank_by="pe")["ranking"]["rank_order"] == "asc"
    assert symbols(screener.screen_companies(universe(), rank_by="pe")) == ["DDD", "0700.HK", "AAA", "BBB", "CCC"]
    assert screener.screen_companies(universe(), rank_by="roe_pct")["ranking"]["rank_order"] == "desc"
    limited = screener.screen_companies(universe(), limit=2)
    assert limited["returned"] == 2 and limited["matched"] == 5


def test_sector_symbol_currency_and_range_filters():
    assert symbols(screener.screen_companies(universe(), {"sectors": ["TECH"], "currencies": ["usd"]},
                                             rank_by="symbol")) == ["AAA", "BBB"]
    assert symbols(screener.screen_companies(universe(), {"symbols": ["ddd"]})) == ["DDD"]
    assert symbols(screener.screen_companies(universe(), {"debt_to_equity_max": 1, "ev_ebitda_min": 5})) == ["AAA"]
    ranged = screener.screen_companies(universe(), {"pb_min": 0.5, "pb_max": 3.2}, rank_by="pb")
    assert symbols(ranged) == ["CCC", "AAA"]


def test_deterministic_and_input_hash_changes_with_input():
    first = screener.screen_companies(universe(), {"pe_max": 30})
    second = screener.screen_companies(universe(), {"pe_max": 30})
    assert first == second
    changed = universe()
    changed[0]["metrics"]["pe"] = 19
    assert screener.screen_companies(changed, {"pe_max": 30})["input_sha256"] != first["input_sha256"]


@pytest.mark.parametrize("records,filters,kwargs", [
    ([], None, {}),
    ([{"symbol": "X", "market": "JP"}], None, {}),
    ([{"symbol": "X", "market": "US", "metrics": {"eps": 1}}], None, {}),
    ([{"symbol": "X", "market": "US", "metrics": {"pe": float("nan")}}], None, {}),
    ([{"symbol": "X", "market": "US", "metrics": {"pe": True}}], None, {}),
    ([{"symbol": "X", "market": "US", "metrics": {"pe": {"source": "x"}}}], None, {}),
    ([{"symbol": "X", "market": "US", "metrics": {"pe": {"value": 1, "as_of": "2026-1-2"}}}], None, {}),
    ([{"symbol": "X", "market": "US", "metrics": {"pe": {"value": 1, "note": "x"}}}], None, {}),
    ([{"symbol": "X", "market": "US", "extra": 1}], None, {}),
    ([{"symbol": "X", "market": "US"}, {"symbol": "x", "market": "US"}], None, {}),
    ([{"symbol": "X", "market": "US", "market_cap_currency": "USDD"}], None, {}),
    ([{"symbol": "X"}], None, {}),
    (universe(), {"unknown": 1}, {}),
    (universe(), {"markets": ["MARS"]}, {}),
    (universe(), {"pe_min": 10, "pe_max": 5}, {}),
    (universe(), {"sectors": []}, {}),
    (universe(), {"pe_max": "10"}, {}),
    (universe(), None, {"rank_by": "eps"}),
    (universe(), None, {"rank_order": "up"}),
    (universe(), None, {"limit": 0}),
    (universe(), None, {"limit": True}),
    (universe(), None, {"include_excluded": "yes"}),
    ({"symbol": "X"}, None, {}),
])
def test_invalid_inputs_are_rejected(records, filters, kwargs):
    with pytest.raises(ValueError):
        screener.screen_companies(records, filters, **kwargs)
    result = server.financial_screen_companies(records, filters, **kwargs)
    assert result["success"] is False and result["error_code"] == "invalid_input"


def test_mcp_wrapper_adds_provenance_and_stays_offline():
    result = server.financial_screen_companies(universe(), {"markets": ["US"]})
    assert result["success"] is True
    assert result["provenance"]["source"] == "caller-supplied universe"
    assert result["provenance"]["market_quote"] is False and result["provenance"]["trading"] is False

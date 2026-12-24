# Offline multi-market company screener

`financial_screen_companies` screens company records that the caller supplies. It works for
US, HK, CN and GLOBAL listings in one call, never uses the network, and never estimates or
fills in a missing metric.

## Input

`universe` is a list of 1..2000 records:

```json
[
  {"symbol": "AAA", "name": "Example Alpha", "market": "US", "sector": "Technology",
   "market_cap_currency": "USD", "source": "Annual report FY2025",
   "metrics": {"pe": 18, "pb": {"value": 3.1, "source": "Exchange close", "as_of": "2026-01-02"},
               "ev_ebitda": 11, "roe_pct": 25, "revenue_growth_pct": 12,
               "debt_to_equity": 0.4, "market_cap": 50000000000}},
  {"symbol": "0700.HK", "market": "HK", "sector": "Technology", "market_cap_currency": "HKD",
   "metrics": {"pe": 15, "roe_pct": 20, "market_cap": 4000000000000}}
]
```

The symbols above are illustrative. `market` is one of `US`, `HK`, `CN`, `GLOBAL`.
Supported metrics: `pe`, `pb`, `ev_ebitda`, `revenue_growth_pct`, `earnings_growth_pct`,
`roe_pct`, `net_margin_pct`, `gross_margin_pct`, `debt_to_equity`, `market_cap`.
Percent metrics use percentage points (12.5 means 12.5%). A metric is either a number, which
inherits the record's `source` (default `caller-supplied record`), or an object with `value`
and optional `source`, `as_of` (ISO date) and `url`. Use `null` or omit a metric when unknown.

`filters` accepts `markets`, `sectors` (case-insensitive), `symbols`, `currencies`, and
`<metric>_min` / `<metric>_max` for every metric, for example
`{"markets": ["US", "HK"], "pe_max": 30, "roe_pct_min": 15}`.

Other arguments: `rank_by` (a metric or `symbol`; default `market_cap`), `rank_order`
(`asc`/`desc`; defaults to ascending for `symbol`, `pe`, `pb`, `ev_ebitda`, `debt_to_equity`
and descending otherwise), `limit` (1..200, default 20) and `include_excluded`.

## Output

- `results`: ranked matches. Each row keeps its record fields and every supplied metric with
  its `source` (and `as_of`/`url` when given), plus `filter_pass_reasons` explaining each
  satisfied filter with the cited source.
- `matched`, `excluded`, `universe_size`, `returned`, normalized `criteria` and `ranking`.
- `excluded_records` (only with `include_excluded: true`, at most 200) with `failed_reasons`,
  including metrics that were missing and therefore could not pass a filter.
- `input_sha256` of the canonical request, so the same screen can be reproduced.

A record that matches the filters but lacks the `rank_by` metric is listed after ranked
matches with a `rank_note`. Market caps are compared as supplied; if records use different
or unlabelled currencies, a limitation says no FX conversion was applied. Filter `currencies`
to compare market caps within one currency.

Invalid records, duplicate `market:symbol` pairs, unknown filter keys, inverted ranges and
non-finite numbers return `invalid_input`. A screen is a research filter, not a recommendation.

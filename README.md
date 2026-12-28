# Arthera Financial Service

Shared financial calculations and evidence tools for Codex, Claude Code and Aria
Code. The service runs independently of aria-code and provides a local stdio MCP
interface using the official MCP Python SDK. No language-model account or API key
is needed for supplied-data calculations.

## Offline gross-margin review

After installing Financial Service and trusted [Document Studio](https://github.com/artheras/arthera-doc-studio)
in the same virtual environment, try:

```sh
arthera-finance-review --demo --output ./finance-review
```

The synthetic example produces an evidence-linked review with Word, Excel and a
checksum manifest. No account, API key or broker connection is required.
[Import local Company Facts or run the same workflow through Aria Code and Ollama](docs/offline-memo-workflow.md).

## Offline backtest audit

`arthera-backtest-audit --example causal --fee-bps 5` generates a reproducible audit
of a fictional close-to-close simulation. It can also use your local CSV and
reports future-data reads, missing lineage, and modeled fees. This command does not
call Aria Code, fetch market data, or send your files anywhere. See the
[backtest audit guide](docs/local-backtest-audit.md).

## Backtest evidence packs

`arthera-backtest-evidence --request backtest.json --output ./backtest-evidence` reruns a
`financial_backtest`-style request from a local JSON file and writes `backtest-evidence.json`,
`EVIDENCE.md` and a `manifest.json` of SHA-256 hashes into a new directory. The offline audit
CLI accepts `--evidence-pack DIR` to export its report in the same layout. Check a pack with
`arthera-backtest-evidence --verify ./backtest-evidence`. See the
[evidence pack guide](docs/backtest-evidence-pack.md) and the
[company screener guide](docs/company-screener.md).

## Verifiable receipts

The MCP tools `financial_screen_companies` and `financial_backtest_evidence_pack` add a
top-level `receipt` object to each successful response (and to a pack that was not run).
The receipt records `schema_version` (`service.receipt.v1`), `service`, `tool`,
`generated_at`, `canonical_payload_sha256`, `input_sha256`, `read_only: true` and
`offline: true`. `canonical_payload_sha256` is the SHA-256 of the canonical JSON form
(sorted keys, compact separators, UTF-8) of every other top-level field of the response.
`verify_receipt(response)` from the receipt module recomputes that hash and returns `False`
if any output field changed. The underlying screener result and the evidence pack files
are unchanged and stay byte-for-byte deterministic. A receipt shows that an output is
unchanged; it does not authenticate the supplied data.

## Install from source

Python 3.11+. Install from source:

```sh
git clone https://github.com/artheras/financial-service.git
cd financial-service
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q
```

On Windows use .venv/Scripts/python.exe and .venv/Scripts/arthera-financial-service.exe.
Install `.[market]` for Yahoo market data and `.[cn]` for the A-share sources (AkShare, Tushare). Source keys (`TUSHARE_TOKEN`, `FINNHUB_API_KEY`, `ALPHA_VANTAGE_KEY`, `FRED_API_KEY`) are read only from the service's environment; the source order can be set in `$FINANCIAL_SERVICE_HOME/datasources.json`. The plain package keeps
the calculation cores free of NumPy/pandas/yfinance requirements.

Broker account, position and order queries are available through the [broker connection guide](docs/broker-connections.md). Each user runs an isolated local service process.
Run `python -m arthera_finance.doctor` in the service environment to check local
broker setup without connecting or displaying credentials. Use `--json` for a
structured report and `--connection ID` to check one configured connection.

## Tools

| Tool | Input and behavior |
|---|---|
| financial_service_info | Version, host-selected network state, no trading capability |
| financial_analyze_statements | Supplied statements; or ticker-based Yahoo/SEC reads when enabled. A historical ticker cutoff requires an SEC filing on or before that date; Yahoo period-end labels are not proof of filing availability. |
| financial_parse_sec_facts | Supplied companyfacts; one aligned annual filing, explicit provenance and stale-period labels |
| financial_verify_memo_margin | Exact issuer and annual reporting period, explicit cutoff, two-decimal gross margin comparison; evidence or a reason; offline |
| financial_risk_metrics | Ordered positive equity values; sample Sharpe, drawdown, total return and annual-frequency assumption |
| financial_backtest | Supplied daily OHLC bars, buy_hold/sma_cross, next-open fills, fees and slippage; optional session-coverage gate; simulation only |
| financial_screen_companies | Offline screen of caller-supplied company records across US, HK, CN and GLOBAL markets by valuation, growth, profitability, leverage, market cap, sector and market; ranked matches with filter-pass reasons and per-metric source citations |
| financial_backtest_evidence_pack | Same inputs as financial_backtest; returns a traceable evidence pack with strategy parameters, execution_model, the full signal/fill trade trail and timing checks, metrics and SHA-256 integrity metadata, plus a Markdown summary; writes no files |
| financial_ichimoku | Ichimoku components and their states for supplied daily bars (at least 78); not a trade signal; no network |
| financial_walk_forward | Walk-forward test of the MA crossover on supplied closes: in-sample parameter choice, out-of-sample result vs buy and hold, costs, no look-ahead; no network |
| financial_market_history | Host-enabled Yahoo unadjusted daily history, source/as_of/retrieved_at; not a live quote |
| financial_broker_connections | This host user's configured connection identifiers; no credentials |
| financial_broker_account | Read a selected account and mask its identifier |
| financial_broker_positions | Read selected-account positions |
| financial_broker_orders | Read existing orders; cannot place or cancel orders |
| financial_quote | Host-enabled quote from the first configured source that answers (yfinance, Finnhub, Alpha Vantage, Tushare, AkShare); names its source, may be delayed |
| financial_fundamentals | Host-enabled PE, PB, ROE, growth, dividend yield and market value; missing metrics are omitted |
| financial_macro_series | Host-enabled FRED series (US10Y, CPI, UNRATE, FEDFUNDS, M2 or any id) or World Bank indicators by country; last 500 observations |
| financial_us_macro | Host-enabled US snapshot from FRED: GDP growth, CPI and core CPI YoY, fed funds, unemployment, 2y/10y yields and curve shape, M2, PPI |
| financial_cn_macro | Host-enabled China snapshot via akshare (`[cn]` extra): CPI, PPI, PMI, GDP growth, LPR, money supply |
| financial_central_bank_rates | Host-enabled Fed, ECB, UK SONIA, Japan call rate and PBOC LPR, each dated and flagged stale after 180 days |
| financial_ohlcv_quality_audit | Offline integrity and session-coverage check for daily OHLCV. Pass an explicit calendar to distinguish missing trading sessions from exchange closures. |
| financial_technical_factors | Momentum, moving averages, volatility, RSI(14), MACD, Bollinger, volume ratio and beta for supplied closes; no network |
| financial_optimize_weights | max_sharpe (long-only search), min_var (analytic) or equal weights for 2..20 date-aligned close series; no network |
| financial_quality_scores | Piotroski F-score and Altman Z'' from supplied current and prior statement fields; missing inputs stay null; no network |
| financial_options_chain | Host-enabled option expiries and chain for one expiry (strike, bid/ask, volume, OI, IV), nearest the money |
| financial_crypto_fear_greed | Host-enabled crypto Fear & Greed index (alternative.me) for the last N days |
| financial_funding_rates | Host-enabled perpetual funding rates from Binance, OKX, Bybit public endpoints (`[crypto]` extra) with cross-exchange spreads; no keys |
| financial_sector_performance | Host-enabled best/worst China industry boards (akshare) or US sector ETFs (yfinance) |
| financial_northbound_flow | Host-enabled Stock Connect northbound net buying; reports `not_disclosed` when the source shows zero |
| financial_limit_up_pool | Host-enabled A-shares closing limit-up on a date, with consecutive limits |
| financial_screen_ashare | Host-enabled A-share screen by PE and market cap, ST excluded, sorted by change, cap, turnover or PE |
| financial_market_indices | Host-enabled major US, China, HK, Japan, UK, German indices and VIX with daily change |
| financial_ashare_history | Host-enabled daily A-share bars from akshare (forward-adjusted by default), same shape as financial_market_history |
| financial_crypto_ohlcv | Host-enabled spot crypto candles from Binance, OKX or Bybit public endpoints (`[crypto]` extra), same shape |
| financial_news | Host-enabled headlines with source, time and link: akshare for A-shares, Finnhub (`FINNHUB_API_KEY`) or yfinance for tickers, NewsAPI (`NEWS_API_KEY`) for queries; no sentiment score |
| financial_futures_snapshot | Host-enabled price, daily change and one-year range for commodity and index futures (gold, crude oil, ES=F, ...) |
| financial_treasury_yields | Host-enabled 13-week, 5-, 10-, 30-year Treasury yields (CBOE indices) with dates |
| financial_peer_comparison | Host-enabled trailing and forward PE, P/B, ROE, dividend yield and market cap against 1..7 caller-named peers, with distance from the peer median |
| financial_datasource_status | Which sources have keys and packages on this host; no network request |

Tool results carry a `provenance` envelope with `source`, `as_of`, `stale`,
`verified`, `market_quote` and `trading` (the SEC facts parser instead returns
per-fact filing provenance). `market_quote` is true only on a successful
`financial_quote` call; data such as historical bars, filings and fundamentals are not quotes. `trading` is always false on this
server. `verified` means the tool returned that payload; it does not mean
caller-supplied inputs were checked against a market.

Missing metrics remain unknown. A successful calculation does not independently
verify caller-supplied data or establish its filing date. Backtests return only the last 100 equity/trade entries,
the source input hash, and their metrics. Use adjusted prices consistently when
appropriate; unadjusted history is explicitly labelled and is not total-return data.
There are no file-reading, broker execution, publishing or paid model tools.

### Audit daily bar coverage before running a backtest

Call `financial_ohlcv_quality_audit` over MCP with daily bars and a pinned
exchange calendar covering your **entire requested date range**, including
sessions before the first or after the last observed bar. Both dates and
`expected_sessions` use `YYYY-MM-DD` with the exchange's session labels.

```json
{
  "bars": [
    {"date": "2025-07-03", "close": 100},
    {"date": "2025-07-08", "close": 102}
  ],
  "expected_sessions": ["2025-07-03", "2025-07-07", "2025-07-08"]
}
```

This synthetic example reports two matched sessions and July 7 missing. July 4
and the weekend are not expected sessions. The response also reports unexpected
dates, duplicate or out-of-order bars, nonpositive prices, and invalid OHLC
ranges without modifying inputs. In explicit-calendar mode, read the
`calendar` fields (date lists capped at 50, counts are full); legacy `gaps` and
`real_gap_days` cover only the heuristic calendar-day mode. Without a session
list, gap categories are guesses, not confirmed market closures. The tool checks
consistency with the supplied schedule; it does not authenticate it or certify
data quality. Check counts and issues directly rather than relying on the score.

To enforce the same completeness requirement during simulation, also pass
`expected_sessions` to `financial_backtest` as a map of every input symbol to
its ordered exchange session dates (for example
`{"TEST": ["2025-07-03", "2025-07-07", "2025-07-08"]}`). The service compares
bars and calendars through the same optional inclusive `as_of`. Missing or
extra sessions return `bar_coverage_incomplete`, a bounded per-symbol
`session_coverage` result and the calendar hash, but no simulation. A
successful gated run includes its coverage and calendar hash too. Omit the
argument to keep the existing simulation behavior; no exchange calendar is
guessed or authenticated.

## Replay a financial memo review offline

After installing the package, run:

```sh
arthera-finance-memo-demo --output ./memo-review
```

This replays *synthetic* filings. The first case compares the memo's **68.00%**
with **74.99%** supported by the supplied values. The second has no matching
gross profit and intentionally returns no margin or difference. Both output
the inputs and the structured review JSON in a new directory. The SHA-256
identifies the canonical supplied Company Facts object, not the SEC original
or the entire request; the period, cutoff and claim are separate fields.

Use `--doc-studio /absolute/path/to/arthera-doc-studio` to write XLSX
and DOCX review copies using the same results. The normal case includes formulas and
a provenance tab; the missing case has blank calculated cells. Formula
recalculation uses LibreOffice when present. No Confluence write, approval
or model access occurs. See the [offline memo workflow](docs/offline-memo-workflow.md)
for exact Aria Code setup, local requests, and deterministic acceptance.

From an MCP client, call `financial_verify_memo_margin` with the decoded SEC
Company Facts object under `facts`, the expected issuer's `expected_cik`, the
exact fiscal annual `period_end`, an inclusive `as_of` date (ISO dates),
and `claimed_margin_pct`, a decimal **percentage** string such as `"68.00"`.
The service uses the latest eligible filing for the requested period and
requires both USD facts from that filing. It never mixes a quarter or older
filing into that pair. It rounds the computed margin to two decimals before
comparing it to the memo. A blocked review explains why: for example, facts
missing, filed after cutoff, conflicting or mismatched basis. Links locate the
filing index and Company Facts data using the supplied CIK and accession;
the SEC documents [the link structure](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data).
The MCP call does not fetch those links or authenticate the supplied data.
This tool accepts annual US GAAP 10-K / 10-K/A only; it does not parse free-form
memo text or PDFs.

## Connect clients

Use the literal absolute path of the arthera-financial-service console script in
the service's venv. A bare command name only works when that venv's bin/Scripts
directory is on the client's PATH, and otherwise starts whichever copy (if any) is
found first, so prefer the absolute path in client configuration. If you launch a
module directly, use `python -I -m arthera_finance.server` with the venv's absolute
interpreter path: plain `python -m` puts the client's current directory, usually an
untrusted workspace, first on the import path.

```sh
codex mcp add arthera-finance -- /absolute/path/to/financial-service/.venv/bin/arthera-financial-service
claude mcp add --transport stdio arthera-finance -- /absolute/path/to/financial-service/.venv/bin/arthera-financial-service
```

For Aria Code:

```text
/mcp finance install "/absolute/path/to/financial-service/.venv/bin/python"
/mcp reload
/mcp tools
```

You can also merge the server entry from the Finance plugin's mcp.json
and restart. The plugin catalogue at https://github.com/artheras/aria-plugins
contains Claude .mcp.json, Codex TOML, Aria configuration, and the finance skill.
Skill installation alone does not install this service.

Networking and broker access are off by default. To enable external financial
data, explicitly set FINANCIAL_SERVICE_NETWORK=1 in the server's host environment;
configure EDGAR_USER_AGENT with your company and contact email for SEC requests.
Do not pass network permission as a tool argument. MCP client configurations
should not hard-code FINANCIAL_SERVICE_NETWORK or FINANCIAL_SERVICE_BROKERS_ENABLED
in the server's env block: a value there overrides the host environment, so a
template that sets "0" silently disables what the host enabled. Leave both unset
in client configuration and let the host environment decide; unset means off.
No live data is fetched in CI. The service uses local stdio transport.

Broker adapters are read-only: the service's adapter copies contain no order
placement or cancellation code, and the broker worker runs isolated (`python -I`)
from the installed package directory so modules in the client's workspace are
never imported next to broker credentials. Install the service into a venv, not
with `pip install --user`, because isolated mode ignores user site-packages.


## arthera-trading (paper orders)

A second MCP server, `arthera-trading`, can place orders. It is separate so
`arthera-financial-service` stays read-only by construction.

| Tool | Changes an account? |
|---|---|
| trading_accounts, trading_account_state, trading_audit | No (read-only) |
| trading_preview_order | No: records a preview that expires in 10 minutes |
| trading_cancel_preview | No: retires a preview |
| trading_execute_order | **Yes**; marked `destructiveHint`, takes only a preview id |

Gates, all owned by the host and none writable through a tool:

- Off unless `ARTHERA_TRADING_ENABLED=1`.
- Accounts and limits come from `$FINANCIAL_SERVICE_HOME/trading.json`. Only `"type": "paper"` exists; fills are simulated at the limit price.
- Limits block, never just warn: position share, single-order share, cash reserve, orders per day, traded value per day.
- `ARTHERA_TRADING_HALT=1`, or a file named `HALT` in the service home, freezes previews and executions.
- An execution re-checks the previewed order against the account as it is at that moment; a preview is single use.
- Every preview, execution, cancellation and refusal is appended to `trading_audit.jsonl`.

```json
{"accounts": [{"id": "paper", "type": "paper", "starting_cash": 100000, "currency": "USD",
  "limits": {"max_position_weight": 0.2, "max_order_weight": 0.1, "min_cash_reserve_weight": 0.02,
             "max_orders_per_day": 20, "max_notional_per_day": 50000}}]}
```

Clients must ask a person before every `trading_execute_order` call; Aria
Code does so for any tool marked `destructiveHint`. Do not add this tool to an
auto-approve list.

## Arthera Web, desktop and iOS

These clients consume this service through the authenticated private Arthera
backend, using the official plugin catalogue. Operators install a pinned service
commit in a separate Python 3.11+ environment; clients opt in per account after
a successful MCP probe. Local stdio configuration does not itself expose an HTTP
endpoint. The backend isolates service workspaces per authenticated owner and
does not accept executable paths from clients.

The hosted finance bridge disables broker access and trading. Healthcare remains
public-literature research only and cannot receive patient records or approve
clinical use. Production storage and networking require explicit operator setup.
Plugin workflows and host templates are maintained in
[aria-plugins](https://github.com/artheras/aria-plugins).

### Review several memo claims in one pass

`arthera-finance-review-batch --facts companyfacts.json --claims examples/batch-claims.csv --cik 320193 --output batch-review`

Use a UTF-8 CSV (the example is for Apple FY2024) with one row per annual claim, an explicit fiscal period end and evidence cutoff. Supported metrics: `gross_margin` in `percent`, and `revenue` or `gross_profit` in `USD` or `USD_millions`. Both amount metrics conservatively require the same coherent annual filing basis used for margin. No FX conversion, external lookup or model is performed.

Open `review.csv` to triage discrepancies, unverified rows and invalid values; `review.json` holds the filing links, cited fields and source fingerprints. `manifest.json` contains checksums and is written last. A completed batch can contain discrepancies or unresolved claims; its exit status is not a report approval.

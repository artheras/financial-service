# Local backtest acceptance

This first audit is model-free and offline. Install Financial Service (Python 3.11+) before running it.
It does not place trades, run submitted strategy code, require credentials, or send data
anywhere. It checks a declared, single-asset, long/flat close-to-close simulation only.

```sh
arthera-backtest-audit --example lookahead --fee-bps 5 --output audit.json
```

The examples generate fictional prices in memory (no fixture file or network).
Both the correct and deliberately leaky 5/30-day crossover use the same close-read
recorder. The correct version shifts the signal to the prior close; the leaky
control uses the current close; and `missing` drops one trace entry.

This audit uses close-to-close returns and a one-way fee. The existing MCP
`financial_backtest` uses next-open fills on OHLC bars; its returns are not directly comparable to this
CLI. Its tool response includes the modeled commission and slippage rates under
`execution_model`, plus `signal_date` and the fill `date` on each returned trade.
These timestamps describe the simulator's own decisions, not market executions or
the availability of external data. The tool still returns only the last 100 trades.

To run the built-in strategy on your own local series (no position file needed):

```sh
arthera-backtest-audit --prices prices.csv --strategy sma-5-30 --fee-bps 5 --output audit.json
```

The strategy records the largest index it actually reads in each period. Warm-up
periods do not read closes and are distinguished from missing evidence. The report
labels this as built-in tracing; it is not evidence for an external strategy.

For a custom strategy, export the simulated positions and their declared data lineage:

- Prices CSV: `day,close`, contiguous integer days starting at 0, positive decimal closes.
- Positions CSV: `day,position,latest_close_day`, every return period (days 1 and later)
  exactly once, position 0 or 1. The last column records the latest close read by
  the strategy for that period. Use `none` if it read no closes, or leave it
  empty if unknown rather than guessing. Imported lineage is a declaration, not
  a measured trace.
- `--fee-bps` is a declared one-way fee applied on position changes; pass 0 explicitly
  for a cost-free control. It is not an estimate of actual trading costs.

```sh
arthera-backtest-audit --prices prices.csv --positions positions.csv --fee-bps 5 --output audit.json
```

The report includes input and auditor SHA-256 hashes, bounded examples of time
violations, gross and net return, and the number of position changes. Replaying
identical inputs with the same script produces identical JSON. Existing output files
are never replaced. Omit `--output` to read JSON from stdout.

| Exit | Meaning |
| --- | --- |
| 0 | The declared trace and cost assumptions passed this limited check |
| 1 | A known close was used after the allowed cutoff |
| 2 | Required evidence is missing, invalid, or the report could not be written |

A pass is not proof the strategy itself is causal unless the trace is reliable. It does
not validate data publication times, actual order fills, slippage not included in the
declared fee, or live performance. Returns from failed or unverifiable runs are
diagnostic only.

Regression test: `python -m unittest discover -s tests -p test_backtest_audit_cli.py`.

## Evidence pack export

Add `--evidence-pack DIR` to any audit run to also write the report as a shareable evidence
pack: `backtest-evidence.json` (the unchanged audit report plus its SHA-256 and pack integrity
hash), `EVIDENCE.md` (a short Markdown summary) and `manifest.json` (file hashes). `DIR` must
not exist. The exit code stays that of the audit unless the pack directory cannot be written,
which exits 2. `--output` still controls the plain JSON report. See the
[evidence pack guide](backtest-evidence-pack.md).

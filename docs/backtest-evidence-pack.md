# Backtest evidence packs

An evidence pack records a backtest so it can be re-checked and shared, in the same spirit as
the shareable memo review export: a JSON record, a Markdown summary and a manifest of
SHA-256 hashes. Packs are deterministic: they contain no timestamps, so identical inputs
produce identical bytes. A pack documents a simulation; it does not authenticate market data,
exchange fills or live performance.

## Next-open simulation (same inputs as `financial_backtest`)

Over MCP, call `financial_backtest_evidence_pack` with the same arguments as
`financial_backtest` (`data`, `strategy`, `starting_cash`, `commission`, `slippage`, `fast`,
`slow`, optional `as_of` and `expected_sessions`). The response contains `evidence_pack` with
the pack fields and a `markdown` summary. The MCP tool writes no files; unlike
`financial_backtest`, the pack lists every trade (capped at 1000 inline, with `trades_sha256`
covering the full list) and omits the full equity curve while keeping its hash.

From the command line, put the same arguments in a JSON file:

```sh
arthera-backtest-evidence --request backtest.json --output ./backtest-evidence
arthera-backtest-evidence --verify ./backtest-evidence
```

Without `--output` the pack JSON is printed. The output directory must not exist.

The pack records:

- `parameters`: strategy, windows, starting cash, commission, slippage, `as_of`;
- `execution_model`: signal at session close, fill at the next simulated session open, cost rates;
- `trades`: every simulated trade with `signal_date`, fill `date`, side, quantity, fill price,
  fee, the supplied bar open on the fill date, and a `timing_check`;
- `timing_check`: whether each fill happened on the next simulated session after its signal;
- `metrics`, `benchmark`, and `equity` with the full curve (file export) and its SHA-256;
- `inputs`: the bars input hash (same as `financial_backtest`'s `input_sha256`), per-symbol
  bar counts and dates, optional calendar hash, and a hash of the simulation modules;
- `integrity.pack_sha256`: SHA-256 of the canonical pack (sorted keys, compact separators)
  without the `integrity` field.

If the bars do not match a supplied calendar, no simulation runs: the pack status is
`not_run` with the coverage result, and the CLI exits 1.

## Close-to-close audit

`arthera-backtest-audit ... --evidence-pack DIR` writes the audit report in the same layout
(`kind: close_to_close_audit`). The two kinds use different execution models and their
returns are not directly comparable.

## Files and verification

| File | Content |
| --- | --- |
| `backtest-evidence.json` | The pack |
| `EVIDENCE.md` | Markdown summary with parameters, metrics, trade trail and hashes |
| `manifest.json` | SHA-256 of the two files above and the pack hash |

`--verify DIR` recomputes the file hashes, the pack integrity hash and checks that the
manifest refers to the same pack. Exit 0 means valid, 1 means a mismatch, 2 means the
directory could not be read.

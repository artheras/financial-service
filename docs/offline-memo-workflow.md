# Review a gross-margin claim offline

This workflow checks one annual US GAAP memo claim against two reported
filing facts, then renders a review DOCX and an Excel workbook from the same
structured result. Both tools are local stdio MCP servers; no model, account,
market data or paid API is needed for the deterministic replay.

## Quickstart

Use Python 3.11+ and install the Finance and Document Studio wheels in one
virtual environment, or install both trusted source checkouts into that
environment. Dependency installation may need internet; running the review
after installation does not. With the virtual environment active:

```sh
arthera-finance-review --demo --output ./finance-review
```

Open `finance-review/SUMMARY.md`, `review.review.docx`, and `review.review.xlsx`.
The demo uses synthetic USD 7,499 gross profit and USD 10,000 revenue for FY
2024 to compare 74.99% with a 68.00% claim (+6.99 percentage points).
The output directory must not exist. `manifest.json` records the hashes of
the generated files and is written only after all requested output succeeds.

For ordinary use, point directly at a previously downloaded SEC Company Facts
JSON file. Supply the issuer's CIK, period end, evidence cutoff, and the claim
in percentage units. The command reads, but does not modify, the original file.

```sh
arthera-finance-review --facts ./companyfacts.json --cik 1234567 \
  --period-end 2024-12-31 --as-of 2025-03-01 --claim 68.00 \
  --output ./private-review
```

Keep the output local or review it before sharing: it contains a replay copy
of the supplied facts. The source file SHA-256, selected filing and XBRL tags
appear alongside the result. The tool does not authenticate the source
independently, parse PDF filings, or infer missing figures. Missing or unusable
evidence produces a `not_verifiable` finding and leaves calculations blank.
Use `--json-only` if you need JSON and Markdown without installing Document Studio.

### Use your own downloaded Ollama model in Aria Code

Start a trusted Ollama instance on your own machine. Choose the exact local
tag from `ollama list`; the flag accepts a user-defined tag and a non-default port.

```sh
arthera-finance-review --demo --output ./aria-finance-review \
  --aria-native /absolute/path/to/aria-native \
  --model your-model:your-tag --port 11434
```

Use the installed native Aria executable from a distribution that includes its
Go runtime; on Windows this is `aria-native.exe`. The command builds temporary
MCP configuration for the single report tool and does not edit your normal
Aria or project configuration. The prompt is fixed, contains no filing data,
and the report's calculations are performed by the verifier, not the model.
The tool stages the preconfigured review once inside a temporary workspace.
If the model repeats the same tool call with no arguments, it receives the
existing receipt; no second staging write occurs. The launcher rejects failed,
incomplete or unexpected tool calls, then checks the staged manifest and
compares the report to its independent calculation before exporting once outside
the agent's turn. If the model cannot complete the review, the command reports
failure instead of switching models. Remove the Aria options to use the
deterministic path.

## Install the local candidate

Use Python 3.11 or newer. Use the provided Financial Service checkout with the
memo patch applied (the older public Finance release does not include the memo
tool) and Document Studio at 2ea7cc60b8b70f6c69837f65d13dfd57c57865eb or a
compatible later version. For a shared local runtime from a directory containing
both checkouts:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install ./financial-service ./arthera-doc-studio
.venv/bin/python -I -c "import arthera_finance.server, arthera_doc_studio.server"
```

Use the literal absolute interpreter and executable paths below. On Windows,
replace .venv/bin with .venv/Scripts and use the .exe launchers.

## Deterministic acceptance

Run from a private folder with the absolute Doc Studio executable path:

```sh
.venv/bin/arthera-finance-memo-demo \
  --output ./memo-review \
  --doc-studio "$PWD/.venv/bin/arthera-doc-studio"
```

The output directory must be new. The default inputs are intentionally
synthetic and do not represent an actual issuer. Both cases produce the original
five-argument request, review JSON, DOCX, XLSX, and a file-hash manifest. The
derived values and JSON are reproducible for the same supplied data. Office
container bytes can change across runs (metadata and ZIP timestamps); the
manifest verifies each run's artifacts, not byte identity across runs.

| Case | Input claim | Calculation | Difference | Evidence |
|---|---:|---:|---:|---|
| Difference | 68.00% | 74.99% | +6.99 pp | FY ended 2024-12-31, filed 2025-02-20, USD 7,499 / 10,000, synthetic CIK 0000000001 |
| Missing evidence | 68.00% | Not available | Not available | Gross profit is missing; no calculation or comparison |

Check the XLSX Review and Evidence sheets and Audit_Provenance. The complete
case carries live calculation formulas; the missing case leaves calculation
cells blank. The DOCX includes the filing date, reporting period, currency,
fact values and provenance hash. The synthetic rows do not include SEC links.
Use --visual-qa to render a one-page PNG for each DOCX. Rendering requires
LibreOffice and Poppler. The XLSX audit records when LibreOffice recalculation
was skipped; do not count that as a verified recalculation. Office export stops
if the supplied amounts exceed Excel's numeric precision or projected
spreadsheet rounding differs from the exact JSON comparison; rerun without
`--doc-studio` for the structured review.

For locally supplied data, pass --request /absolute/path/to/request.json with
exactly the five keys in difference.inputs.json. The claim is a decimal
**percentage string**, e.g. "68.00"; the dates are ISO YYYY-MM-DD. The tool
never fetches and does not independently authenticate submitted Company Facts.
It can identify why a comparison is unavailable but does not parse PDFs, infer
a fiscal period, recommend trades or approve any external write. Links in a
caller-supplied report identify the cited filing but are not fetched. Do not
present a demonstration fixture as a real filing.

## Aria Code setup and prompt

In a dedicated workspace, add these entries to its .mcp.json (merge into
existing mcpServers rather than replacing them). Create a private output folder
first, and only give Document Studio that folder as its write root.

```json
{
  "mcpServers": {
    "arthera-finance": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["-I", "-m", "arthera_finance.server"],
      "env": {
        "FINANCIAL_SERVICE_NETWORK": "0",
        "FINANCIAL_SERVICE_BROKERS_ENABLED": "0",
        "ARTHERA_TRADING_ENABLED": "0"
      }
    },
    "doc-studio": {
      "command": "/absolute/path/to/.venv/bin/arthera-doc-studio",
      "env": {"DOC_STUDIO_WORKSPACE": "/absolute/path/to/private-output"}
    }
  }
}
```

Start Aria Code in that workspace. Use /mcp tools to confirm discovery (and
/mcp reload if supported by your build). In installations with /mcp finance
install, that command can register the Finance interpreter instead of editing
the Finance entry. Do not register the trading console script.

Suggested prompt, after copying the two generated *.inputs.json files into the
workspace:

> Offline review only. Read difference.inputs.json and missing-evidence.inputs.json.
> Call the registered financial_verify_memo_margin tool for each request; preserve
> the percentage string and exact dates. Use the returned filing and evidence
> fields, not your own financial calculations. Report the claim, computed
> percentage, difference in percentage points, filing date, period, currency,
> amounts and input SHA. If the response is not_verifiable, report its reason
> and leave calculated values blank. Both cases are synthetic. Do not use the
> network, broker tools, or external writes. For approved local exports, run the
> deterministic memo replay command above with a new directory and its absolute
> Doc Studio path; do not synthesize alternate calculations or source links.

The deterministic CLI uses the same Finance verifier and talks to Document
Studio over stdio. The raw Finance MCP tool is independently tested. A model's
tool selection and argument handling are a separate client check.

## Prepare a reduced evidence summary for sharing

Private review is the default and continues to save the raw inputs needed for
local replay, plus its full filing provenance and optional DOCX/XLSX. Do not
share that folder as-is. Create a new, separate directory using the standalone
profile:

```sh
arthera-finance-review --demo --shareable --output ./shareable-demo
arthera-finance-review --facts ./local-companyfacts.json --cik 1234567 \
  --period-end 2024-12-31 --as-of 2025-03-01 --claim 68.00 \
  --shareable --output ./shareable-review
```

This writes only `EVIDENCE.md`, `evidence-summary.json`, and a manifest hashing
those two files (not the inputs). The summary keeps the percentage comparison,
period/cutoff, filing date and reporting basis when available. It omits the
issuer ID, accession, URLs, exact source amounts, tags, raw facts, source
paths/hashes, and replay files. A blocked result has no calculated values.
No Office documents, model or Aria replay are included in this profile. Review
the remaining dates and percentages before sharing externally. The summary
does not independently authenticate the input.

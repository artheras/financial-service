"""Replay a synthetic memo with and without enough evidence. No network or live writes."""
import argparse
import asyncio
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from .memo_check import verify_margin


def fixture():
    def filing(year, filed, accession, revenue, gross):
        base = {"form": "10-K", "start": f"{year}-01-01", "end": f"{year}-12-31",
                "filed": filed, "accn": accession}
        return [{**base, "val": revenue}, {**base, "val": gross}]

    revenue, gross = filing(2024, "2025-02-20", "0000000001-25-000001", 10000, 7499)
    newer_revenue, newer_gross = filing(2025, "2026-02-20", "0000000001-26-000001", 10000, 8200)
    return {"cik": 1, "entityName": "Synthetic fixture (not an actual issuer)", "facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [revenue, newer_revenue]}},
        "GrossProfit": {"units": {"USD": [gross, newer_gross]}},
    }}}


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def replay(output):
    facts = fixture()
    inputs = {"expected_cik": "1", "period_end": "2024-12-31", "as_of": "2025-03-01",
              "claimed_margin_pct": "68.00"}
    cases = []
    for name in ("difference", "missing-evidence"):
        if name == "missing-evidence":
            del facts["facts"]["us-gaap"]["GrossProfit"]
        record = verify_margin(facts, **inputs, synthetic=True)
        dump(output / f"{name}.inputs.json", {"facts": facts, **inputs})
        dump(output / f"{name}.review.json", record)
        cases.append((name, record))
    lines = ["# Arthera gross margin review", "", "Synthetic data. Review only; no approval or external write.",
             "", "| Case | Memo | Calculated | Difference | Reason |", "|---|---:|---:|---:|---|"]
    for name, r in cases:
        pct = f"{r['verified_margin_pct']}%" if r["verified_margin_pct"] is not None else "—"
        pp = f"{r['difference_pp']} pp" if r["difference_pp"] is not None else "—"
        lines.append(f"| {name} | {r['claimed_margin_pct']}% | {pct} | {pp} | {r['reason'] or 'Review difference'} |")
    (output / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cases


def display_amount(amount):
    value = Decimal(amount)
    decimals = max(2, -value.as_tuple().exponent)
    return f"{value:,.{decimals}f}"


def workbook_amounts(review):
    """Do not build live formulas from amounts Excel cannot represent faithfully."""
    amounts = [Decimal(e["value"]) for e in review["evidence"]]
    values = [float(amount) for amount in amounts]
    if any(Decimal(format(value, ".15g")) != amount for amount, value in zip(amounts, values, strict=True)):
        raise ValueError("Filing amount exceeds Excel precision; use the exact JSON review without --doc-studio")
    if review["verified_margin_pct"] is not None:
        revenue, gross_profit = values
        ratio = Decimal(str(gross_profit / revenue * 100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if ratio != Decimal(review["verified_margin_pct"]):
            raise ValueError("Excel arithmetic would differ from the verified margin; use the JSON review without --doc-studio")
    return values


def review_sections(review):
    filing = review["filing"] or {}
    verified = review["verified_margin_pct"]
    diff = review["difference_pp"]
    if verified is None:
        disposition = f"Not verifiable: {review['reason']}. No calculated margin or difference."
    else:
        disposition = "Difference requires human review." if diff != "0.00" else "Matches at two decimal places."
    evidence = [
        [e["field"].replace("_", " ").capitalize(), f"{e['unit']} {display_amount(e['value'])}",
         ", ".join(e["tags"])] for e in review["evidence"]
    ]
    source = [
        f"Source: {review['source']}. Provided facts were not independently authenticated.",
        f"FY end: {review['period_end']}; evidence cutoff: {review['as_of']}.",
    ]
    if filing:
        source.extend([
            f"Fiscal start: {filing['period_start']}; filed: {filing['filed']}; currency basis: {filing['currency']}.",
            f"{filing['form']} accession: {filing['accession']}; CIK: {review['cik']}.",
        ])
    if review.get("source_file_sha256"):
        source.append(f"Supplied file SHA-256: {review['source_file_sha256']}")
    if filing.get("filing_index_url"):
        source.append(filing["filing_index_url"])
    return [
        {"heading": "Finding", "paragraphs": [disposition],
         "table": {"headers": ["Memo claim", "Evidence-based margin", "Difference"],
                   "rows": [[f"{review['claimed_margin_pct']}%", f"{verified}%" if verified is not None else "Not available",
                             f"{Decimal(diff):+.2f} pp" if diff is not None else "Not available"]]}},
        {"heading": "Filing and evidence", "paragraphs": source,
         **({"table": {"headers": ["Fact", "Filing amount", "XBRL tag"],
                       "rows": evidence}} if evidence else {})},
        {"heading": "Reproduce the comparison",
         "paragraphs": ["Gross profit divided by revenue, expressed as a percentage.",
                        f"Company Facts SHA-256: {review['input_sha256']}",
                        "Review only. No approval, model call or external write."]},
    ]


async def export_artifacts(studio, output, cases, *, visual_qa=False):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    def payload(result, action):
        if result.isError:
            raise RuntimeError(f"Doc Studio {action} failed")
        data = result.structuredContent
        if data is None and len(result.content) == 1 and result.content[0].type == "text":
            data = json.loads(result.content[0].text)
        if not isinstance(data, dict) or not data.get("ok"):
            reason = data.get("error", "missing result") if isinstance(data, dict) else "invalid result"
            raise RuntimeError(f"Doc Studio {action} failed: {reason}")
        return data

    env = {"DOC_STUDIO_WORKSPACE": str(output)}
    if os.getenv("XDG_CACHE_HOME"):
        env["XDG_CACHE_HOME"] = os.environ["XDG_CACHE_HOME"]
    params = StdioServerParameters(
        command=str(studio) if studio else sys.executable,
        args=[] if studio else ["-I", "-m", "arthera_doc_studio.server"],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=120)) as s:
            await s.initialize()
            for name, r in cases:
                resolved = r["verified_margin_pct"] is not None
                old = float(Decimal(r["claimed_margin_pct"]) / 100)
                row = ["Gross margin", old, None, None, r["reason"] or r["status"]]
                if resolved:
                    row[2:4] = ["=ROUND(Evidence!B3/Evidence!B2*100,2)/100", "=ROUND((C2-B2)*100,2)"]
                numeric_values = workbook_amounts(r)
                evidence = [[e["field"], number, e["unit"], ", ".join(e["tags"]),
                             e["accession"], e["filed"], e["start"], e["end"], e["value"]]
                            for e, number in zip(r["evidence"], numeric_values, strict=True)]
                filing = r["filing"] or {}
                provenance = {
                    "Company Facts SHA-256": r["input_sha256"], "FY end": r["period_end"], "As of": r["as_of"],
                    "CIK": r["cik"], "Filing date": filing.get("filed", ""), "Filing accession": filing.get("accession", ""),
                    "Filing currency": filing.get("currency", ""), "Source": r["source"], "Status": r["status"],
                    "Limitations": "Provided facts not independently authenticated. Review only; no external write.",
                }
                if r.get("source_file_sha256"):
                    provenance["Supplied file SHA-256"] = r["source_file_sha256"]
                if filing.get("filing_index_url"):
                    provenance["Filing index (not fetched)"] = filing["filing_index_url"]
                workbook = payload(await s.call_tool("doc_build_xlsx", {
                    "output_path": f"{name}.review.xlsx", "title": "Arthera gross margin review",
                    "run_formula_audit": resolved,
                    "sheets": [{"name": "Review", "headers": ["Metric", "Memo", "Calculated", "Difference (pp)", "Status"],
                                "rows": [row], "number_formats": {"B": "0.00%", "C": "0.00%", "D": "0.00"}},
                               {"name": "Evidence", "headers": ["Fact", "Formula input", "Unit", "SEC tags", "Accession",
                                                                "Filed", "Start", "End", "Exact supplied amount"],
                                "rows": evidence}],
                    "provenance": provenance,
                }), f"workbook export for {name}")
                audit = workbook["formula_audit"]["status"]
                if audit in {"audit_failed", "errors_found"}:
                    raise RuntimeError(f"Doc Studio formula audit {audit} for {name}")
                dump(output / f"{name}.xlsx-audit.json", {
                    "formula_audit": audit, "sha256": workbook["output_sha256"], "total_formulas": workbook["total_formulas"],
                })

                document = payload(await s.call_tool("doc_build_docx", {
                    "output_path": f"{name}.review.docx", "title": "Gross Margin Review",
                    "subtitle": "Synthetic filing evidence" if r["source"] == "synthetic fixture" else "Supplied filing evidence",
                    "sections": review_sections(r),
                }), f"Word export for {name}")
                accepted = {"docx_sha256": document["output_sha256"], "xlsx_sha256": workbook["output_sha256"],
                            "companyfacts_sha256": r["input_sha256"],
                            "request_file_sha256": sha256((output / f"{name}.inputs.json").read_bytes()).hexdigest(),
                            "status": r["status"]}
                if visual_qa:
                    qa = payload(await s.call_tool("doc_render_visual_qa", {
                        "input_path": f"{name}.review.docx", "output_dir": "preview",
                        "dpi": 144, "max_pages": 3,
                    }), f"Word render for {name}")
                    if qa["total_pages"] != 1:
                        raise RuntimeError(f"Expected a one-page review for {name}")
                    accepted["docx_rendered_pages"] = qa["total_pages"]
                dump(output / f"{name}.artifacts.json", accepted)


def replay_request(request_path, output):
    with request_path.open("rb") as handle:
        payload = handle.read(20 * 1024 * 1024 + 4097)
    if len(payload) > 20 * 1024 * 1024 + 4096:
        raise ValueError("Request exceeds maximum supported input size")
    request = json.loads(payload)
    expected = {"facts", "expected_cik", "period_end", "as_of", "claimed_margin_pct"}
    if not isinstance(request, dict) or request.keys() != expected:
        raise ValueError("Request must contain exactly the five MCP verification arguments")
    review = verify_margin(**request)
    dump(output / "supplied.inputs.json", request)
    dump(output / "supplied.review.json", review)
    return [("supplied", review)]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=Path("memo-review"), help="New directory; existing files are not overwritten")
    p.add_argument("--doc-studio", type=Path, help="Optional path to the trusted local arthera-doc-studio console executable")
    p.add_argument("--request", type=Path, help="Optional local JSON request containing the five memo MCP arguments")
    p.add_argument("--visual-qa", action="store_true", help="Render and require one page per DOCX (needs LibreOffice + Poppler)")
    args = p.parse_args()
    if args.visual_qa and not args.doc_studio:
        p.error("--visual-qa requires --doc-studio")
    output = args.output.resolve()
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        p.error("Output directory already exists; use a new directory")
    cases = replay_request(args.request, output) if args.request else replay(output)
    if args.doc_studio:
        asyncio.run(export_artifacts(args.doc_studio.absolute(), output, cases, visual_qa=args.visual_qa))
    for name, result in cases:
        print(f"{name}: {result['verified_margin_pct'] or result['reason']}")
    print(f"Review files: {output}")


if __name__ == "__main__":
    main()

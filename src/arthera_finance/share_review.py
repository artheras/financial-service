"""Create a deliberately small review summary, never a redacted replay bundle."""

import hashlib

from .memo_demo import dump

_NOTICE = "Review only. Provided facts were not independently authenticated."
_PRIVATE = "Check the retained percentages and dates before sharing."
_REASON = {
    "entity_mismatch": "The supplied issuer does not match.",
    "period_after_cutoff": "The period ends after the cutoff.",
    "filed_after_cutoff": "The filing was not available by the cutoff.",
    "period_or_basis_mismatch": "The required facts do not share the reporting basis.",
    "missing_evidence": "Required filing evidence is missing.",
    "conflicting_evidence": "The supplied facts disagree.",
    "invalid_revenue": "The supplied revenue cannot be used.",
}


def export_shareable(output, review, *, synthetic=False):
    """Project verifier output to an explicit allowlist. Do not copy private files."""
    status = review["status"]
    if status not in {"matches", "difference", "not_verifiable"}:
        raise ValueError("Unexpected review status")
    filed = review["filing"]
    reason = _REASON.get(review["reason"], "Not enough matching evidence.") if status == "not_verifiable" else None
    record = {
        "schema": "aria.finance.shareable-review.v1",
        "data_type": "synthetic_example" if synthetic else "caller_supplied",
        "metric": "gross_margin",
        "formula": "gross profit / revenue × 100",
        "status": status,
        "reason": reason,
        "period_end": review["period_end"],
        "as_of": review["as_of"],
        "filing_date": filed["filed"] if filed else None,
        "reporting_currency_basis": "USD" if filed else None,
        "claimed_margin_pct": review["claimed_margin_pct"],
        "calculated_margin_pct": review["verified_margin_pct"] if status != "not_verifiable" else None,
        "difference_pp": review["difference_pp"] if status != "not_verifiable" else None,
        "independently_authenticated": False,
        "notice": _NOTICE,
        "share_warning": _PRIVATE,
    }
    lines = [
        "# Gross margin evidence summary", "",
        "Synthetic example; not an actual issuer." if synthetic else "Based on caller-supplied filing facts.",
        _NOTICE, "", f"- Fiscal period end: {record['period_end']}",
        f"- Evidence cutoff: {record['as_of']}",
    ]
    if record["filing_date"]:
        lines.append(f"- Filing date: {record['filing_date']} (USD reporting basis)")
    lines.append(f"- Memo claim: {record['claimed_margin_pct']}%")
    if record["calculated_margin_pct"] is None:
        lines.extend([f"- Not verifiable: {record['reason']}", "- Calculated margin and difference: unavailable"])
    else:
        lines.extend([
            f"- Calculated: {record['calculated_margin_pct']}%",
            f"- Difference: {record['difference_pp']} percentage points",
        ])
    lines.extend(["", f"Method: {record['formula']}.", "", _PRIVATE])

    # A distinct new folder and filenames prevent mixing with a previous private bundle.
    output.mkdir(mode=0o700, exist_ok=False)
    dump(output / "evidence-summary.json", record)
    (output / "EVIDENCE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    dump(output / "manifest.json", {
        "schema": "aria.finance.shareable-manifest.v1",
        "files": {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
                  for name in ("EVIDENCE.md", "evidence-summary.json")},
    })
    return record

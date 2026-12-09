"""Deterministic annual gross-margin checks against supplied SEC companyfacts."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import re

from . import api
from .sec_statements import INCOME_TAGS, _value

_FIELDS = ("revenue", "gross_profit")
_CENT = Decimal("0.01")
_FORMS = {"10-K", "10-K/A"}


def _date(s):
    if isinstance(s, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        try:
            return date.fromisoformat(s)
        except ValueError:
            pass
    return None


def _cik(value):
    if type(value) not in (str, int) or not re.fullmatch(r"[0-9]{1,10}", str(value)) or not int(value):
        return None
    return str(value).zfill(10)


def _observations(gaap, end):
    """Yield only well-formed observations for the requested end date."""
    for field in _FIELDS:
        for tag in INCOME_TAGS[field]:
            concept = gaap.get(tag)
            units = concept.get("units") if isinstance(concept, dict) else None
            for unit, rows in units.items() if isinstance(units, dict) else ():
                for row in rows if isinstance(rows, list) else ():
                    if not isinstance(row, dict) or row.get("end") != end.isoformat():
                        continue
                    start, filed = _date(row.get("start")), _date(row.get("filed"))
                    form, accession = row.get("form"), row.get("accn")
                    value = _value(row)
                    if (start is None or filed is None or start > end or filed < end
                            or not isinstance(form, str) or form not in _FORMS or not isinstance(accession, str)
                            or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
                            or value is None or abs(value) > 10**16):
                        continue
                    yield field, unit, start, filed, accession, form, tag, Decimal(str(value))


def verify_margin(facts, expected_cik, period_end, as_of, claimed_margin_pct, *, synthetic=False):
    """Compare a claim in percentage units at two decimal places, with evidence or a reason."""
    cik, end, cutoff = _cik(expected_cik), _date(period_end), api.parse_as_of(as_of)
    if cik is None or end is None or cutoff is None:
        raise ValueError("Expected CIK, fiscal period end and as-of date are required")
    if not isinstance(claimed_margin_pct, str) or not re.fullmatch(r"-?[0-9]{1,6}(?:\.[0-9]{1,2})?", claimed_margin_pct):
        raise ValueError("claimed_margin_pct must be a decimal string in percentage units (for example 68.00)")
    payload = api.bounded_json(facts, 20 * 1024 * 1024)
    gaap = facts.get("facts", {}).get("us-gaap") if isinstance(facts, dict) and isinstance(facts.get("facts"), dict) else None
    if not isinstance(gaap, dict):
        raise ValueError("facts must be a decoded SEC companyfacts object with facts.us-gaap")
    claimed = Decimal(claimed_margin_pct).quantize(_CENT)
    out = {
        "success": True, "schema_version": 1, "metric": "gross_margin",
        "status": "not_verifiable", "reason": None, "cik": cik,
        "period_end": end.isoformat(), "as_of": cutoff.isoformat(),
        "claimed_margin_pct": str(claimed), "verified_margin_pct": None, "difference_pp": None,
        "formula": "gross_profit / revenue * 100", "comparison_decimals": 2,
        "input_sha256": hashlib.sha256(payload).hexdigest(),
        "filing": None, "evidence": [], "source": "synthetic fixture" if synthetic else "caller-supplied SEC companyfacts",
        "provenance": {"independently_verified": False, "market_quote": False, "trading": False},
    }

    def blocked(reason):
        return {**out, "reason": reason}

    if _cik(facts.get("cik")) != cik:
        return blocked("entity_mismatch")
    if end > cutoff:
        return blocked("period_after_cutoff")

    rows = list(_observations(gaap, end))
    annual = [r for r in rows if 335 <= (end - r[2]).days <= 395]
    available = [r for r in annual if r[3] <= cutoff]
    if not available:
        if annual:
            return blocked("filed_after_cutoff")
        if any(r[3] <= cutoff for r in rows):
            return blocked("period_or_basis_mismatch")
        return blocked("missing_evidence")

    filed = max(r[3] for r in available)
    latest = [r for r in available if r[3] == filed]
    keys = {(r[4], r[2], r[5]) for r in latest}
    if len(keys) != 1:
        return blocked("conflicting_evidence")
    accession, start, form = next(iter(keys))
    out["filing"] = {"accession": accession, "filed": filed.isoformat(),
                     "period_start": start.isoformat(), "form": form, "currency": "USD"}
    if not synthetic:
        archive = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
        out["filing"]["filing_index_url"] = f"{archive}/{accession}-index.htm"
        out["filing"]["companyfacts_url"] = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

    vals = {}
    for field in _FIELDS:
        matches = [r for r in latest if r[0] == field and r[1] == "USD"]
        if len({r[7] for r in matches}) > 1:
            return blocked("conflicting_evidence")
        if matches:
            vals[field] = matches[0][7]
            out["evidence"].append({"field": field, "value": str(vals[field]), "unit": "USD",
                                    "tags": sorted({r[6] for r in matches}),
                                    "accession": accession, "filed": filed.isoformat(),
                                    "start": start.isoformat(), "end": end.isoformat()})
    if len(vals) != len(_FIELDS):
        missing = set(_FIELDS).difference(vals)
        # Evidence in another unit, quarter or filing is not a substitute for the chosen filing.
        if any(r[0] in missing and r[3] <= cutoff for r in rows):
            return blocked("period_or_basis_mismatch")
        return blocked("missing_evidence")
    if vals["revenue"] < Decimal("0.01"):
        return blocked("invalid_revenue")

    with localcontext() as ctx:
        ctx.prec = 45
        margin = (vals["gross_profit"] / vals["revenue"] * 100).quantize(_CENT, rounding=ROUND_HALF_UP)
        delta = margin - claimed
    return {**out, "status": "matches" if delta == 0 else "difference",
            "verified_margin_pct": str(margin), "difference_pp": str(delta)}

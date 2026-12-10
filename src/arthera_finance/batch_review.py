"""Review a spreadsheet of annual financial claims against one local SEC Company Facts file."""
import argparse
from collections import Counter
import csv
from decimal import Decimal, localcontext
import hashlib
import io
import json
from pathlib import Path
import re

from .memo_check import _cik, _date, verify_margin
from .review_cli import load_facts

_FIELDS = ("claim_id", "metric", "period_end", "as_of", "claimed_value", "unit")
_METRICS = {"gross_margin": {"percent"}, "revenue": {"USD", "USD_millions"},
            "gross_profit": {"USD", "USD_millions"}}
_MAX_BYTES = 256 * 1024
_MAX_ROWS = 100
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
_AMOUNT = re.compile(r"-?[0-9]{1,17}(?:\.[0-9]{1,6})?")
_MARGIN = re.compile(r"-?[0-9]{1,6}(?:\.[0-9]{1,2})?")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _load_claims(path):
    with path.open("rb") as f:
        raw = f.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("Claims CSV exceeds 256 KiB")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if tuple(next(reader, ())) != _FIELDS:
        raise ValueError("Claims CSV header must be " + ",".join(_FIELDS))
    claims, ids = [], set()
    for row in reader:
        if not row:
            continue
        if len(claims) >= _MAX_ROWS:
            raise ValueError("Claims CSV exceeds 100 claims")
        if len(row) != len(_FIELDS) or not _ID.fullmatch(row[0]) or row[0].casefold() in ids:
            raise ValueError(f"Claims CSV line {reader.line_num}: invalid or duplicate claim ID, or missing columns")
        ids.add(row[0].casefold())
        claims.append(dict(zip(_FIELDS, row), source_line=reader.line_num))
    if not claims:
        raise ValueError("Claims CSV is empty")
    return claims, _sha(raw)


def _json(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _calc(claim, facts, cik, cache):
    metric, unit = claim["metric"], claim["unit"]
    claim_value = claim["claimed_value"]
    period, cutoff = claim["period_end"], claim["as_of"]
    base = dict(claim, verified_value=None, difference=None, filing=None, evidence=[])
    if metric not in _METRICS:
        return dict(base, status="invalid_claim", reason="unsupported_metric")
    if unit not in _METRICS[metric]:
        return dict(base, status="invalid_claim", reason="unsupported_unit")
    if not (_date(period) and _date(cutoff)):
        return dict(base, status="invalid_claim", reason="invalid_date")
    if not (_MARGIN if metric == "gross_margin" else _AMOUNT).fullmatch(claim_value):
        return dict(base, status="invalid_claim", reason="invalid_decimal")
    key = (period, cutoff)
    if key not in cache:
        cache[key] = verify_margin(facts, cik, period, cutoff, "0")
    source = cache[key]
    base.update(filing=source["filing"], evidence=source["evidence"])
    if source["status"] == "not_verifiable":
        return dict(base, status="not_verifiable", reason=source["reason"])
    if metric == "gross_margin":
        value = Decimal(source["verified_margin_pct"])
    else:
        record = next(item for item in source["evidence"] if item["field"] == metric)
        with localcontext() as ctx:
            ctx.prec = 45
            value = Decimal(record["value"]).scaleb(-6) if unit == "USD_millions" else Decimal(record["value"])
    with localcontext() as ctx:
        ctx.prec = 45
        delta = value - Decimal(claim_value)
    return dict(base, status="matches" if delta == 0 else "difference", reason=None,
                verified_value=format(value, "f"), difference=format(delta, "f"))


def _csv(rows):
    stream = io.StringIO(newline="")
    fields = ("claim_id", "source_line", "metric", "period_end", "as_of", "claimed_value", "unit",
              "status", "verified_value", "difference", "reason", "filing_url")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        safe = {k: row.get(k) for k in fields}
        if row["status"] == "invalid_claim":
            # Invalid cells can contain arbitrary content; never emit spreadsheet formulas.
            for k in ("metric", "unit", "claimed_value", "period_end", "as_of"):
                safe[k] = ""
        safe["filing_url"] = (row.get("filing") or {}).get("filing_index_url")
        writer.writerow(safe)
    return stream.getvalue().encode("utf-8-sig")


def review_batch(facts_path, claims_path, output, cik):
    if _cik(cik) is None:
        raise ValueError("Valid CIK required")
    claims, claims_hash = _load_claims(claims_path)
    facts, facts_hash = load_facts(facts_path)
    # Validate the file and issuer even if none of the input claims are valid.
    if not isinstance(facts, dict) or not isinstance(facts.get("facts"), dict) or not isinstance(facts["facts"].get("us-gaap"), dict):
        raise ValueError("Expected Company Facts JSON with facts.us-gaap")
    if _cik(facts.get("cik")) != _cik(cik):
        raise ValueError("Company Facts CIK does not match the requested issuer")
    cache = {}
    rows = [_calc(row, facts, cik, cache) for row in claims]
    counts = Counter(r["status"] for r in rows)
    summary = {
        "schema": "aria.finance.batch-review.v1", "cik": _cik(cik),
        "source": "caller-supplied SEC Company Facts; not independently authenticated",
        "source_file_sha256": facts_hash, "claims_file_sha256": claims_hash,
        "counts": {key: counts[key] for key in ("matches", "difference", "not_verifiable", "invalid_claim")},
        "rows": rows,
    }
    files = {"review.csv": _csv(rows), "review.json": _json(summary)}
    manifest = _json({"schema": "aria.finance.batch-review-manifest.v1",
                      "files": {name: _sha(raw) for name, raw in files.items()}})
    output.mkdir(mode=0o700, exist_ok=False)
    for name, raw in (*files.items(), ("manifest.json", manifest)):
        with (output / name).open("xb") as f:
            f.write(raw)
    return summary["counts"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facts", required=True, type=Path)
    parser.add_argument("--claims", required=True, type=Path, help="UTF-8 CSV of annual claims")
    parser.add_argument("--cik", required=True)
    parser.add_argument("--output", required=True, type=Path, help="New directory; existing files are never overwritten")
    args = parser.parse_args(argv)
    try:
        counts = review_batch(args.facts, args.claims, args.output, args.cik)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"Batch review not completed: {exc}\n")
    print("Batch reviewed: " + ", ".join(f"{key}={value}" for key, value in counts.items()))

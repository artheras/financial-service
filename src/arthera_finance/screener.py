"""Deterministic offline multi-market company screener over caller-supplied universe records.

Every metric value comes from the caller's records. Nothing is fetched, estimated or
filled in: a record missing a metric that a filter needs is excluded with that reason.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date

from .api import bounded_json, finite

SCHEMA = "finance.company-screen.v1"
MARKETS = ("US", "HK", "CN", "GLOBAL")
MAX_RECORDS = 2000
MAX_LIMIT = 200

# metric -> (minimum, maximum, comparison note)
METRICS = {
    "pe": (-1e6, 1e6, "ratio"),
    "pb": (-1e6, 1e6, "ratio"),
    "ev_ebitda": (-1e6, 1e6, "ratio"),
    "revenue_growth_pct": (-1e6, 1e6, "percent points, e.g. 12.5 for 12.5%"),
    "earnings_growth_pct": (-1e6, 1e6, "percent points, e.g. 12.5 for 12.5%"),
    "roe_pct": (-1e6, 1e6, "percent points"),
    "net_margin_pct": (-1e6, 1e6, "percent points"),
    "gross_margin_pct": (-1e6, 1e6, "percent points"),
    "debt_to_equity": (-1e6, 1e6, "ratio"),
    "market_cap": (0, 1e18, "in the record's own market_cap_currency"),
}
FILTER_KEYS = {"markets", "sectors", "symbols", "currencies"} | {
    f"{metric}_{bound}" for metric in METRICS for bound in ("min", "max")
}
_SYMBOL = re.compile(r"[A-Za-z0-9.^=/:-]{1,32}")
_RECORD_KEYS = {"symbol", "name", "market", "sector", "market_cap_currency", "metrics", "source"}


def _text(value, name, limit=80):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{name} must be a non-empty string of at most {limit} characters")
    return value.strip()


def _iso(value, name):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError(f"{name} must be an ISO YYYY-MM-DD date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} must be an ISO YYYY-MM-DD date") from None
    if parsed.isoformat() != value:
        raise ValueError(f"{name} must be an ISO YYYY-MM-DD date")
    return value


def _market(value, name):
    if not isinstance(value, str) or value.strip().upper() not in MARKETS:
        raise ValueError(f"{name} must be one of: {', '.join(MARKETS)}")
    return value.strip().upper()


def _metric(raw, metric, symbol, record_source):
    """Normalize a metric given as a number or {value, source, as_of, url}."""
    low, high, _ = METRICS[metric]
    if isinstance(raw, dict):
        unknown = set(raw) - {"value", "source", "as_of", "url"}
        if unknown:
            raise ValueError(f"{symbol}.{metric} has unsupported fields: {', '.join(sorted(unknown))}")
        if "value" not in raw:
            raise ValueError(f"{symbol}.{metric} requires value")
        value = raw["value"]
        source = _text(raw["source"], f"{symbol}.{metric}.source", 200) if raw.get("source") is not None else record_source
        as_of = _iso(raw["as_of"], f"{symbol}.{metric}.as_of") if raw.get("as_of") is not None else None
        url = _text(raw["url"], f"{symbol}.{metric}.url", 500) if raw.get("url") is not None else None
    else:
        value, source, as_of, url = raw, record_source, None, None
    if value is None:
        return None
    entry = {"value": finite(value, f"{symbol}.{metric}", low, high), "source": source}
    if as_of is not None:
        entry["as_of"] = as_of
    if url is not None:
        entry["url"] = url
    return entry


def _record(raw, index, seen):
    if not isinstance(raw, dict):
        raise ValueError(f"universe[{index}] must be an object")
    unknown = set(raw) - _RECORD_KEYS
    if unknown:
        raise ValueError(f"universe[{index}] has unsupported fields: {', '.join(sorted(map(str, unknown)))}")
    symbol = raw.get("symbol")
    if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
        raise ValueError(f"universe[{index}].symbol must be 1..32 letters, digits or .^=/:-")
    market = _market(raw.get("market"), f"{symbol}.market")
    key = (market, symbol.upper())
    if key in seen:
        raise ValueError(f"duplicate record for {market}:{symbol}")
    seen.add(key)
    source = _text(raw["source"], f"{symbol}.source", 200) if raw.get("source") is not None else "caller-supplied record"
    metrics_raw = raw.get("metrics", {})
    if not isinstance(metrics_raw, dict):
        raise ValueError(f"{symbol}.metrics must be an object")
    unknown = set(metrics_raw) - set(METRICS)
    if unknown:
        raise ValueError(f"{symbol}.metrics has unsupported metrics: {', '.join(sorted(map(str, unknown)))}")
    metrics = {}
    for metric, value in metrics_raw.items():
        entry = _metric(value, metric, symbol, source)
        if entry is not None:
            metrics[metric] = entry
    record = {"symbol": symbol, "market": market, "source": source, "metrics": metrics}
    if raw.get("name") is not None:
        record["name"] = _text(raw["name"], f"{symbol}.name", 120)
    if raw.get("sector") is not None:
        record["sector"] = _text(raw["sector"], f"{symbol}.sector")
    if raw.get("market_cap_currency") is not None:
        currency = _text(raw["market_cap_currency"], f"{symbol}.market_cap_currency", 3).upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError(f"{symbol}.market_cap_currency must be a 3-letter code")
        record["market_cap_currency"] = currency
    return record


def _string_list(value, name, transform=lambda v: v):
    if not isinstance(value, list) or not 1 <= len(value) <= 200:
        raise ValueError(f"{name} must be a list of 1..200 strings")
    return [transform(_text(v, name)) for v in value]


def _filters(filters):
    if filters is None:
        return {}
    if not isinstance(filters, dict):
        raise ValueError("filters must be an object")
    unknown = set(filters) - FILTER_KEYS
    if unknown:
        raise ValueError(f"unsupported filter keys: {', '.join(sorted(map(str, unknown)))}")
    out = {}
    for key, value in filters.items():
        if value is None:
            continue
        if key == "markets":
            out[key] = sorted(set(_string_list(value, key, lambda v: _market(v, key))))
        elif key in ("sectors", "symbols", "currencies"):
            items = _string_list(value, key, str.upper if key != "sectors" else str.casefold)
            if key == "currencies" and any(not re.fullmatch(r"[A-Z]{3}", c) for c in items):
                raise ValueError("currencies must be 3-letter codes")
            out[key] = sorted(set(items))
        else:
            metric = key.rsplit("_", 1)[0]
            low, high, _ = METRICS[metric]
            out[key] = finite(value, key, low, high)
    for metric in METRICS:
        lo, hi = out.get(f"{metric}_min"), out.get(f"{metric}_max")
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"{metric}_min must not exceed {metric}_max")
    return out


def _fmt(value):
    return format(value, ".6g")


def _evaluate(record, filters):
    """Return (passed_reasons, failed_reasons) for one record."""
    passed, failed = [], []

    def check_membership(key, actual, label, fold=lambda v: v):
        allowed = filters.get(key)
        if allowed is None:
            return
        if actual is None:
            failed.append(f"{label} missing; cannot check {key}")
        elif fold(actual) in allowed:
            passed.append(f"{label} {actual} is in {key} {allowed}")
        else:
            failed.append(f"{label} {actual} is not in {key} {allowed}")

    check_membership("markets", record["market"], "market")
    check_membership("sectors", record.get("sector"), "sector", str.casefold)
    check_membership("symbols", record["symbol"], "symbol", str.upper)
    if "currencies" in filters:
        check_membership("currencies", record.get("market_cap_currency"), "market_cap_currency", str.upper)
    for metric in METRICS:
        lo, hi = filters.get(f"{metric}_min"), filters.get(f"{metric}_max")
        if lo is None and hi is None:
            continue
        entry = record["metrics"].get(metric)
        if entry is None:
            failed.append(f"{metric} missing; cannot apply its filter")
            continue
        value = entry["value"]
        cite = f"source: {entry['source']}" + (f", as_of {entry['as_of']}" if entry.get("as_of") else "")
        if lo is not None:
            (passed if value >= lo else failed).append(
                f"{metric} {_fmt(value)} {'>=' if value >= lo else '<'} {metric}_min {_fmt(lo)} ({cite})")
        if hi is not None:
            (passed if value <= hi else failed).append(
                f"{metric} {_fmt(value)} {'<=' if value <= hi else '>'} {metric}_max {_fmt(hi)} ({cite})")
    return passed, failed


def screen_companies(universe, filters=None, rank_by="market_cap", rank_order="", limit=20,
                     include_excluded=False):
    raw = bounded_json({"universe": universe, "filters": filters}, 4_000_000)
    if not isinstance(universe, list) or not 1 <= len(universe) <= MAX_RECORDS:
        raise ValueError(f"universe must be a list of 1..{MAX_RECORDS} company records")
    criteria = _filters(filters)
    if rank_by not in METRICS and rank_by != "symbol":
        raise ValueError(f"rank_by must be symbol or one of: {', '.join(METRICS)}")
    if rank_order == "":
        rank_order = "asc" if rank_by in ("symbol", "pe", "pb", "ev_ebitda", "debt_to_equity") else "desc"
    if rank_order not in ("asc", "desc"):
        raise ValueError("rank_order must be asc or desc")
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be an integer from 1 to {MAX_LIMIT}")
    if type(include_excluded) is not bool:
        raise ValueError("include_excluded must be a boolean")

    seen, records = set(), []
    for index, item in enumerate(universe):
        records.append(_record(item, index, seen))

    limitations = [
        "Screens only the supplied records; it does not fetch, estimate or fill missing metrics.",
        "Metric definitions, periods and currencies are the caller's responsibility; sources are cited, not verified.",
        "A screen is a research filter, not a recommendation.",
    ]
    currencies = sorted({r.get("market_cap_currency") for r in records if r.get("market_cap_currency")})
    unlabelled = any("market_cap" in r["metrics"] and "market_cap_currency" not in r for r in records)
    if len(currencies) > 1 or (currencies and unlabelled):
        limitations.append("Market caps span more than one or unlabelled currency and were compared without FX conversion.")

    matched, excluded = [], []
    for record in records:
        passed, failed = _evaluate(record, criteria)
        if failed:
            excluded.append({"symbol": record["symbol"], "market": record["market"], "failed_reasons": failed})
            continue
        matched.append((record, passed))

    if rank_by == "symbol":
        matched.sort(key=lambda item: (item[0]["market"], item[0]["symbol"].upper()), reverse=rank_order == "desc")
        unranked = []
    else:
        ranked = [item for item in matched if rank_by in item[0]["metrics"]]
        unranked = [item for item in matched if rank_by not in item[0]["metrics"]]
        ranked.sort(key=lambda item: (item[0]["market"], item[0]["symbol"].upper()))
        ranked.sort(key=lambda item: item[0]["metrics"][rank_by]["value"], reverse=rank_order == "desc")
        unranked.sort(key=lambda item: (item[0]["market"], item[0]["symbol"].upper()))
        matched = ranked + unranked

    results = []
    for rank, (record, passed) in enumerate(matched[:limit], 1):
        row = {k: v for k, v in record.items() if k != "metrics"}
        row.update(rank=rank, metrics=record["metrics"],
                   filter_pass_reasons=passed or ["no filters supplied; record kept as given"])
        if rank_by != "symbol" and rank_by not in record["metrics"]:
            row["rank_note"] = f"{rank_by} missing; listed after ranked matches in market/symbol order"
        results.append(row)

    out = {
        "success": True, "schema": SCHEMA, "source": "caller-supplied universe",
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "universe_size": len(records), "matched": len(matched), "excluded": len(excluded),
        "returned": len(results),
        "criteria": criteria, "ranking": {"rank_by": rank_by, "rank_order": rank_order, "limit": limit},
        "results": results, "limitations": limitations,
    }
    if include_excluded:
        excluded.sort(key=lambda item: (item["market"], item["symbol"].upper()))
        out["excluded_records"] = excluded[:MAX_LIMIT]
        out["excluded_records_truncated"] = len(excluded) > MAX_LIMIT
    bounded_json(out, 8_000_000)
    return out

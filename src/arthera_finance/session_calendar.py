"""Compare daily bar dates with a caller-supplied session list; no provider calls."""

from datetime import date


def parse_session_date(raw):
    if not isinstance(raw, str) or len(raw) != 10:
        return None
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == raw else None


def parse_expected_sessions(expected_sessions):
    if not isinstance(expected_sessions, list) or not 1 <= len(expected_sessions) <= 5000:
        raise ValueError("expected_sessions must contain 1..5000 dates")
    dates = [parse_session_date(raw) for raw in expected_sessions]
    if any(day is None for day in dates):
        raise ValueError("expected_sessions must use valid YYYY-MM-DD dates")
    if any(left >= right for left, right in zip(dates, dates[1:])):
        raise ValueError("expected_sessions must be strictly increasing with no duplicate dates")
    return dates


def session_coverage(expected_dates, observed_dates):
    expected, observed = set(expected_dates), set(observed_dates)
    missing = sorted(expected - observed)
    unexpected = sorted(observed - expected)
    return {
        "mode": "caller-supplied",
        "expected_session_count": len(expected),
        "matched_session_count": len(expected & observed),
        "missing_session_count": len(missing),
        "missing_sessions": [day.isoformat() for day in missing[:50]],
        "unexpected_session_count": len(unexpected),
        "unexpected_sessions": [day.isoformat() for day in unexpected[:50]],
    }

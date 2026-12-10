import csv
import hashlib
import json

import pytest

from arthera_finance.batch_review import main, review_batch
from arthera_finance.memo_demo import fixture

_HEADER = "claim_id,metric,period_end,as_of,claimed_value,unit\n"
_ROW = "valid,gross_margin,2024-12-31,2025-03-01,74.99,percent\n"


@pytest.fixture
def inputs(tmp_path):
    facts, claims = tmp_path / "facts.json", tmp_path / "claims.csv"
    data = fixture()
    facts.write_text(json.dumps(data), encoding="utf-8")
    return facts, claims, data


def test_batch_matches_with_audit_and_independent_row_outcomes(inputs, tmp_path):
    facts, claims, _ = inputs
    claims.write_text(_HEADER + _ROW
                      + "wrong-margin,gross_margin,2024-12-31,2025-03-01,68,percent\n"
                      + "wrong-scale,revenue,2024-12-31,2025-03-01,10000,USD_millions\n"
                      + "exact,gross_profit,2024-12-31,2025-03-01,7499,USD\n"
                      + "early,gross_margin,2024-12-31,2025-02-19,74.99,percent\n"
                      + "unknown,unknown,2024-12-31,2025-03-01,3,USD\n"
                      + "bad-unit,revenue,2024-12-31,2025-03-01,10000,EUR\n"
                      + "bad-date,revenue,2024-02-30,2025-03-01,10000,USD\n"
                      + "bad-cell,revenue,2024-12-31,2025-03-01,=1+2,USD\n", encoding="utf-8-sig")
    out = tmp_path / "out"
    main(["--facts", str(facts), "--claims", str(claims), "--cik", "1", "--output", str(out)])
    bundle = json.loads((out / "review.json").read_text(encoding="utf-8"))
    assert bundle["counts"] == {"matches": 2, "difference": 2, "not_verifiable": 1, "invalid_claim": 4}
    assert bundle["source_file_sha256"] == hashlib.sha256(facts.read_bytes()).hexdigest()
    assert bundle["claims_file_sha256"] == hashlib.sha256(claims.read_bytes()).hexdigest()
    rows = {r["claim_id"]: r for r in bundle["rows"]}
    assert rows["wrong-margin"]["difference"] == "6.99"
    assert rows["wrong-scale"]["verified_value"] == "0.010000"
    assert rows["wrong-scale"]["difference"] == "-9999.990000"
    assert rows["exact"]["evidence"][1]["value"] == "7499"
    assert rows["exact"]["filing"]["filed"] == "2025-02-20"
    assert rows["early"]["reason"] == "filed_after_cutoff"
    assert rows["early"]["verified_value"] is None
    assert rows["bad-cell"]["reason"] == "invalid_decimal"
    with (out / "review.csv").open(encoding="utf-8-sig", newline="") as stream:
        table = {r["claim_id"]: r for r in csv.DictReader(stream)}
    assert table["bad-cell"]["claimed_value"] == ""
    assert table["exact"]["filing_url"].endswith("-index.htm")
    assert table["exact"]["source_line"] == "5"
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    second = tmp_path / "second"
    review_batch(facts, claims, second, "1")
    for name in (*manifest["files"], "manifest.json"):
        assert (out / name).read_bytes() == (second / name).read_bytes()
    with pytest.raises(FileExistsError):
        review_batch(facts, claims, out, "1")


@pytest.mark.parametrize("raw", [_HEADER, "bad\n", _HEADER + _ROW * 2,
                                 _HEADER + "bad,\n", _HEADER + '"unfinished\n',
                                 _HEADER + _ROW + _ROW.replace("valid", "Valid"),
                                 " " * (256 * 1024 + 1)])
def test_batch_rejects_invalid_file_without_outputs(inputs, tmp_path, raw):
    facts, claims, _ = inputs
    claims.write_text(raw, encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises((ValueError, csv.Error)):
        review_batch(facts, claims, out, "1")
    assert not out.exists()


def test_wrong_cik_stops_batch(inputs, tmp_path):
    facts, claims, _ = inputs
    claims.write_text(_HEADER + _ROW, encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="does not match"):
        review_batch(facts, claims, out, "2")
    assert not out.exists()


def test_one_filing_basis_is_reused(inputs, tmp_path, monkeypatch):
    from arthera_finance import batch_review

    facts, claims, _ = inputs
    claims.write_text(_HEADER + _ROW
                      + "x,revenue,2024-12-31,2025-03-01,10000,USD\n"
                      + "y,gross_profit,2024-12-31,2025-02-20,7499,USD\n", encoding="utf-8")
    orig = batch_review.verify_margin
    seen = []

    def observe(*args):
        seen.append(args[2:4])
        return orig(*args)

    monkeypatch.setattr(batch_review, "verify_margin", observe)
    review_batch(facts, claims, tmp_path / "out", "1")
    assert seen == [("2024-12-31", "2025-03-01"), ("2024-12-31", "2025-02-20")]

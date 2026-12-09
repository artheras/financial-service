from copy import deepcopy
import json
import subprocess
import sys

import pytest

from arthera_finance.memo_check import verify_margin
from arthera_finance.memo_demo import fixture


ARGS = {"expected_cik": "1", "period_end": "2024-12-31", "as_of": "2025-03-01",
        "claimed_margin_pct": "68.00"}


def check(facts=None, **overrides):
    return verify_margin(fixture() if facts is None else facts, **{**ARGS, **overrides})


def usd(facts, tag):
    return facts["facts"]["us-gaap"][tag]["units"]["USD"]


def assert_no_conclusion(report, reason):
    assert report["status"] == "not_verifiable"
    assert report["reason"] == reason
    assert report["verified_margin_pct"] is report["difference_pp"] is None


def test_auditable_difference_and_deterministic_payload():
    facts = fixture()
    report = check(facts)
    assert report == check(deepcopy(facts))
    assert (report["status"], report["verified_margin_pct"], report["difference_pp"]) == ("difference", "74.99", "6.99")
    assert report["provenance"]["independently_verified"] is False
    assert len(report["input_sha256"]) == 64
    assert report["filing"]["filed"] == "2025-02-20"
    assert report["filing"]["filing_index_url"] == (
        "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/0000000001-25-000001-index.htm"
    )
    assert [(e["field"], e["value"], e["tags"]) for e in report["evidence"]] == [
        ("revenue", "10000", ["Revenues"]), ("gross_profit", "7499", ["GrossProfit"]),
    ]


def test_matches_and_rounds_at_display_precision():
    facts = fixture()
    usd(facts, "GrossProfit")[0]["val"] = 7498.5
    assert check(facts, claimed_margin_pct="74.99")["status"] == "matches"


def test_missing_gross_does_not_fall_back_to_different_year():
    facts = fixture()
    usd(facts, "GrossProfit").pop(0)
    report = check(facts)
    assert_no_conclusion(report, "missing_evidence")
    assert [e["field"] for e in report["evidence"]] == ["revenue"]


def test_disclosure_cutoff_and_exact_requested_period():
    assert_no_conclusion(check(as_of="2025-02-19"), "filed_after_cutoff")
    assert_no_conclusion(check(period_end="2025-12-31"), "period_after_cutoff")
    assert check(as_of="2025-02-20")["verified_margin_pct"] == "74.99"
    report = check(as_of="2026-03-01")
    assert report["period_end"] == "2024-12-31" and report["verified_margin_pct"] == "74.99"


@pytest.mark.parametrize("variant", ["quarter", "currency", "prior_filing"])
def test_never_combine_incompatible_source_basis(variant):
    facts = fixture()
    gross = usd(facts, "GrossProfit")[0]
    if variant == "quarter":
        gross["start"] = "2024-10-01"
    if variant == "currency":
        facts["facts"]["us-gaap"]["GrossProfit"]["units"] = {"CAD": [gross]}
    if variant == "prior_filing":
        gross.update(accn="0000000001-25-000002", filed="2025-02-19")
    assert_no_conclusion(check(facts), "period_or_basis_mismatch")


def test_quarter_same_end_does_not_override_annual():
    facts = fixture()
    usd(facts, "GrossProfit").append({**usd(facts, "GrossProfit")[0], "start": "2024-10-01", "val": 100000})
    assert check(facts)["verified_margin_pct"] == "74.99"


def test_conflicting_aliases_fail_closed():
    facts = fixture()
    facts["facts"]["us-gaap"]["SalesRevenueNet"] = {"units": {"USD": [
        {**usd(facts, "Revenues")[0], "val": 9000}
    ]}}
    assert_no_conclusion(check(facts), "conflicting_evidence")


def test_newer_amendment_does_not_mix_old_filing_or_allow_look_ahead():
    facts = fixture()
    usd(facts, "GrossProfit").append({**usd(facts, "GrossProfit")[0], "form": "10-K/A",
                                     "filed": "2025-02-25", "accn": "0000000001-25-000002", "val": 7600})
    assert check(facts, as_of="2025-02-21")["verified_margin_pct"] == "74.99"
    assert_no_conclusion(check(facts), "period_or_basis_mismatch")


def test_entity_and_revenue_guard():
    assert_no_conclusion(check(expected_cik="2"), "entity_mismatch")
    facts = fixture()
    usd(facts, "Revenues")[0]["val"] = 0
    assert_no_conclusion(check(facts), "invalid_revenue")


@pytest.mark.parametrize("claim", ["68%", "NaN", "0.6800", "1e2", "1000000"])
def test_requires_unambiguous_percentage_units(claim):
    with pytest.raises(ValueError, match="percentage units"):
        check(claimed_margin_pct=claim)


async def test_real_mcp_stdio_comparison_and_missing():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "arthera_finance.server"],
                                   env={"FINANCIAL_SERVICE_NETWORK": "0"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            facts = fixture()
            for variant in ("difference", "not_verifiable"):
                result = await session.call_tool("financial_verify_memo_margin", dict(facts=facts, **ARGS))
                assert not result.isError
                wire = result.structuredContent or json.loads(result.content[0].text)
                assert wire == check(facts)
                assert wire["status"] == variant
                facts["facts"]["us-gaap"].pop("GrossProfit", None)


def test_one_command_replays_and_refuses_to_overwrite(tmp_path):
    path = tmp_path / "review"
    command = [sys.executable, "-m", "arthera_finance.memo_demo", "--output", str(path)]
    subprocess.run(command, check=True, capture_output=True, timeout=20)
    reports = [json.loads((path / f"{n}.review.json").read_text()) for n in ("difference", "missing-evidence")]
    for name, report in zip(("difference", "missing-evidence"), reports, strict=True):
        args = json.loads((path / f"{name}.inputs.json").read_text())
        assert report == verify_margin(**args, synthetic=True)
        assert report["source"] == "synthetic fixture"
        assert "filing_index_url" not in report["filing"]
    assert reports[0]["difference_pp"] == "6.99"
    assert_no_conclusion(reports[1], "missing_evidence")
    assert subprocess.run(command, capture_output=True, timeout=20).returncode != 0

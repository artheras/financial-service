
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

from arthera_finance.memo_demo import fixture, review_sections, workbook_amounts
from arthera_finance.memo_check import verify_margin


ARGS = {"expected_cik": "1", "period_end": "2024-12-31", "as_of": "2025-03-01", "claimed_margin_pct": "68.00"}


def test_report_structure_retains_filing_values_only_when_supported():
    evidence = fixture()
    report = verify_margin(evidence, **ARGS, synthetic=True)
    sections = review_sections(report)
    assert sections[0]["table"]["rows"] == [["68.00%", "74.99%", "+6.99 pp"]]
    assert sections[1]["table"]["rows"] == [
        ["Revenue", "USD 10,000.00", "Revenues"],
        ["Gross profit", "USD 7,499.00", "GrossProfit"],
    ]
    assert any("filed: 2025-02-20" in line for line in sections[1]["paragraphs"])
    del evidence["facts"]["us-gaap"]["GrossProfit"]
    blocked = review_sections(verify_margin(evidence, **ARGS, synthetic=True))
    assert blocked[0]["table"]["rows"] == [["68.00%", "Not available", "Not available"]]
    assert "missing_evidence" in blocked[0]["paragraphs"][0]


def test_local_request_retains_selected_review_parameters(tmp_path):
    request = tmp_path / "request.json"
    request.write_text(json.dumps(dict(facts=fixture(), **ARGS)), encoding="utf-8")
    out = tmp_path / "out"
    subprocess.run([sys.executable, "-m", "arthera_finance.memo_demo", "--request", str(request),
                    "--output", str(out)], check=True, timeout=20)
    assert json.loads((out / "supplied.inputs.json").read_text()) == dict(facts=fixture(), **ARGS)
    result = json.loads((out / "supplied.review.json").read_text())
    assert result["verified_margin_pct"] == "74.99"
    assert result["provenance"]["independently_verified"] is False


def test_real_office_exports_and_manifests(tmp_path):
    studio = os.environ.get("ARIA_TEST_DOC_STUDIO")
    if not studio:
        pytest.skip("Set ARIA_TEST_DOC_STUDIO to the installed console launcher")
    from docx import Document
    from openpyxl import load_workbook

    out = tmp_path / "out"
    command = [sys.executable, "-m", "arthera_finance.memo_demo", "--output", str(out), "--doc-studio", studio]
    visual = os.environ.get("ARIA_TEST_DOC_STUDIO_VISUAL") == "1"
    if visual:
        assert shutil.which("soffice") and shutil.which("pdftoppm")
        command.append("--visual-qa")
    subprocess.run(command, check=True, timeout=180)
    for name, has_calculation in (("difference", True), ("missing-evidence", False)):
        docx_path = out / f"{name}.review.docx"
        xlsx_path = out / f"{name}.review.xlsx"
        doc = Document(docx_path)
        assert "filed: 2025-02-20" in "\n".join(p.text for p in doc.paragraphs)
        excel = load_workbook(xlsx_path)
        assert ("74.99%" if has_calculation else "Not available") == doc.tables[0].cell(1, 1).text
        if has_calculation:
            assert excel["Review"]["C2"].value == "=ROUND(Evidence!B3/Evidence!B2*100,2)/100"
            assert excel["Evidence"]["B3"].value / excel["Evidence"]["B2"].value == pytest.approx(0.7499)
        else:
            assert excel["Review"]["C2"].value is None and excel["Review"]["D2"].value is None
        excel.close()
        manifest = json.loads((out / f"{name}.artifacts.json").read_text())
        assert manifest["docx_sha256"] == hashlib.sha256(docx_path.read_bytes()).hexdigest()
        assert manifest["xlsx_sha256"] == hashlib.sha256(xlsx_path.read_bytes()).hexdigest()
        assert manifest["request_file_sha256"] == hashlib.sha256((out / f"{name}.inputs.json").read_bytes()).hexdigest()
        if visual:
            assert manifest["docx_rendered_pages"] == 1



def test_excel_export_blocks_silent_loss_of_significant_digits():
    facts = fixture()
    source = facts["facts"]["us-gaap"]
    source["Revenues"]["units"]["USD"][0]["val"] = 9_123_456_789_012_345
    review = verify_margin(facts, **ARGS, synthetic=True)
    assert review["verified_margin_pct"] is not None
    with pytest.raises(ValueError, match="exceeds Excel precision"):
        workbook_amounts(review)

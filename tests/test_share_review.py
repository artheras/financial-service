import hashlib
import json
import subprocess
import sys

from arthera_finance.memo_demo import fixture


def cli(*args):
    return subprocess.run([sys.executable, "-I", "-m", "arthera_finance.review_cli", *map(str, args)],
                          capture_output=True, text=True, check=False, timeout=20)


def test_supplied_facts_shareable_output_does_not_contain_private_material(tmp_path):
    facts = fixture()
    marker = "PRIVATE_FINANCE_SENTINEL_DO_NOT_SHARE"
    facts["entityName"] = marker
    facts["private_note"] = {"path": "/home/example/private/ledger.xlsx", "replay": marker}
    source = tmp_path / f"{marker}.json"
    raw = json.dumps(facts).encode()
    source.write_bytes(raw)
    args = ["--facts", source, "--cik", "1", "--period-end", "2024-12-31",
            "--as-of", "2025-03-01", "--claim", "68.00"]
    private = tmp_path / "private"
    assert cli(*args, "--json-only", "--output", private).returncode == 0
    full = json.loads((private / "review.review.json").read_text())
    assert full["source_file_sha256"] == hashlib.sha256(raw).hexdigest()

    output = tmp_path / marker
    cmd = [*args, "--shareable", "--output", output]
    run = cli(*cmd)
    assert run.returncode == 0, run.stderr
    contents = {path.name: path.read_text() for path in output.iterdir()}
    assert set(contents) == {"EVIDENCE.md", "evidence-summary.json", "manifest.json"}
    summary = json.loads(contents["evidence-summary.json"])
    assert summary["status"] == "difference"
    assert summary["calculated_margin_pct"] == "74.99" and summary["difference_pp"] == "6.99"
    assert summary["filing_date"] == "2025-02-20" and summary["reporting_currency_basis"] == "USD"
    all_text = "\n".join([run.stdout, run.stderr, *contents.values()])
    for secret in (marker, str(tmp_path), full["source_file_sha256"], full["input_sha256"],
                   "0000000001", "sec.gov", "GrossProfit", "Revenues", "7499", "10000"):
        assert secret not in all_text
    manifest = json.loads(contents["manifest.json"])
    assert set(manifest["files"]) == {"EVIDENCE.md", "evidence-summary.json"}
    assert all(hashlib.sha256((output / name).read_bytes()).hexdigest() == digest
               for name, digest in manifest["files"].items())
    rerun = cli(*cmd)
    assert rerun.returncode != 0 and str(tmp_path) not in rerun.stderr
    assert contents == {path.name: path.read_text() for path in output.iterdir()}


def test_shareable_summary_keeps_synthetic_label_and_missing_values(tmp_path):
    demo = tmp_path / "demo"
    assert cli("--demo", "--shareable", "--output", demo).returncode == 0
    assert "not an actual issuer" in (demo / "EVIDENCE.md").read_text()
    facts = fixture()
    del facts["facts"]["us-gaap"]["GrossProfit"]
    src = tmp_path / "facts.json"
    src.write_text(json.dumps(facts))
    output = tmp_path / "missing"
    out = cli("--facts", src, "--cik", "1", "--period-end", "2024-12-31",
              "--as-of", "2025-03-01", "--claim", "68.00", "--shareable", "--output", output)
    assert out.returncode == 0, out.stderr
    summary = json.loads((output / "evidence-summary.json").read_text())
    assert summary["status"] == "not_verifiable"
    assert summary["calculated_margin_pct"] is None and summary["difference_pp"] is None
    assert "Required filing evidence is missing" in (output / "EVIDENCE.md").read_text()


def test_shareable_mode_never_hands_request_to_aria(tmp_path):
    output = tmp_path / "out"
    run = cli("--demo", "--shareable", "--aria-native", "/unused", "--model", "fake", "--output", output)
    assert run.returncode != 0 and not output.exists()

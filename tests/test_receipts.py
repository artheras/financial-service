"""Unified verifiable SHA-256 receipts on the offline screener and backtest evidence pack."""
import copy
import json

from arthera_finance import receipt, screener, server

from test_backtest_evidence import request
from test_screener import universe


def screen():
    return server.financial_screen_companies(universe(), {"pe_max": 30})


def pack_response():
    return server.financial_backtest_evidence_pack(**request())


def test_screener_response_carries_unified_receipt():
    result = screen()
    rec = result["receipt"]
    assert rec["schema_version"] == "service.receipt.v1"
    assert rec["service"] == "financial-service" and rec["tool"] == "financial_screen_companies"
    assert rec["read_only"] is True and rec["offline"] is True
    assert rec["algorithm"] == "sha256"
    assert rec["input_sha256"] == result["input_sha256"]
    assert len(rec["canonical_payload_sha256"]) == 64
    assert rec["generated_at"]
    assert receipt.verify_receipt(result) is True
    # Existing fields are preserved.
    assert result["success"] is True and result["schema"] == "finance.company-screen.v1"
    assert "provenance" in result and result["results"]


def test_evidence_pack_response_carries_unified_receipt_and_pack_is_unchanged():
    response = pack_response()
    rec = response["receipt"]
    assert rec["tool"] == "financial_backtest_evidence_pack"
    assert rec["read_only"] is True and rec["offline"] is True
    assert rec["input_sha256"] == response["evidence_pack"]["inputs"]["bars_sha256"]
    assert receipt.verify_receipt(response) is True
    pack = response["evidence_pack"]
    assert "receipt" not in pack
    assert pack["integrity"]["pack_sha256"] and pack["markdown"].startswith("# Backtest evidence pack")


def test_canonical_hash_is_deterministic_and_key_order_independent():
    payload = {"b": [1, 2, {"z": 1, "a": "\u00e9"}], "a": {"y": None, "x": 1.5}}
    reordered = json.loads(json.dumps({"a": {"x": 1.5, "y": None}, "b": [1, 2, {"a": "\u00e9", "z": 1}]}))
    assert receipt.canonical(payload) == receipt.canonical(reordered)
    assert receipt.payload_sha256(payload) == receipt.payload_sha256(reordered)
    first = receipt.attach_receipt(payload, service="financial-service", tool="t", generated_at="2026-01-01T00:00:00+00:00")
    second = receipt.attach_receipt(reordered, service="financial-service", tool="t", generated_at="2026-02-02T00:00:00+00:00")
    assert first["receipt"]["canonical_payload_sha256"] == second["receipt"]["canonical_payload_sha256"]
    # The receipt itself is excluded from the hashed payload, so generated_at does not change it.
    assert receipt.payload_sha256(first) == receipt.payload_sha256(payload)


def test_same_screen_inputs_give_same_payload_hash():
    assert screen()["receipt"]["canonical_payload_sha256"] == screen()["receipt"]["canonical_payload_sha256"]
    assert pack_response()["receipt"]["canonical_payload_sha256"] == pack_response()["receipt"]["canonical_payload_sha256"]


def test_tampering_with_any_output_field_fails_verification():
    result = screen()
    for key in [k for k in result if k != "receipt"]:
        tampered = copy.deepcopy(result)
        value = tampered[key]
        if isinstance(value, bool):
            tampered[key] = not value
        elif isinstance(value, (int, float)):
            tampered[key] = value + 1
        elif isinstance(value, str):
            tampered[key] = value + "x"
        elif isinstance(value, list):
            tampered[key] = value + ["tampered"]
        elif isinstance(value, dict):
            tampered[key] = {**value, "tampered": True}
        else:
            tampered[key] = "tampered"
        assert receipt.verify_receipt(tampered) is False, key
    changed = copy.deepcopy(result)
    changed["results"][0]["rank"] = 99
    assert receipt.verify_receipt(changed) is False
    removed = copy.deepcopy(result)
    removed.pop("limitations")
    assert receipt.verify_receipt(removed) is False
    added = copy.deepcopy(result)
    added["extra"] = 1
    assert receipt.verify_receipt(added) is False


def test_tampering_with_evidence_pack_fails_verification():
    response = pack_response()
    tampered = copy.deepcopy(response)
    tampered["evidence_pack"]["metrics"] = {**tampered["evidence_pack"]["metrics"], "total_return": 12345}
    assert receipt.verify_receipt(tampered) is False
    forged = copy.deepcopy(response)
    forged["evidence_pack"]["status"] = "recorded"
    forged["receipt"]["canonical_payload_sha256"] = "0" * 64
    assert receipt.verify_receipt(forged) is False


def test_missing_or_malformed_receipt_does_not_verify():
    result = screen()
    bare = {k: v for k, v in result.items() if k != "receipt"}
    assert receipt.verify_receipt(bare) is False
    assert receipt.verify_receipt(None) is False
    bad = copy.deepcopy(result)
    bad["receipt"]["schema_version"] = "other"
    assert receipt.verify_receipt(bad) is False
    bad = copy.deepcopy(result)
    bad["receipt"]["canonical_payload_sha256"] = "not-a-hash"
    assert receipt.verify_receipt(bad) is False


def test_underlying_screener_output_stays_deterministic_without_receipt():
    direct = screener.screen_companies(universe(), {"pe_max": 30})
    assert "receipt" not in direct
    assert direct == screener.screen_companies(universe(), {"pe_max": 30})


def test_invalid_screener_input_returns_error_without_receipt():
    result = server.financial_screen_companies([], None)
    assert result["success"] is False and "receipt" not in result


def test_not_run_evidence_pack_still_gets_a_verifiable_receipt():
    sessions = {"TEST": ["2026-02-01", "2026-02-02", "2026-02-03"]}
    response = server.financial_backtest_evidence_pack(**request(expected_sessions=sessions))
    if "evidence_pack" in response:
        assert receipt.verify_receipt(response) is True
        assert isinstance(response["receipt"]["input_sha256"], str)

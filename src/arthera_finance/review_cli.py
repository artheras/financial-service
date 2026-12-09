"""Generate an offline gross-margin review, directly or via an explicit local Aria tool."""
import argparse
import asyncio
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from .memo_check import verify_margin
from .memo_demo import dump, export_artifacts, fixture, workbook_amounts

_TOOL = "work_build_finance_report"
_ARIA_TOOL = "mcp__localfinance__" + _TOOL
_LIMIT = 20 * 1024 * 1024


def load_facts(path):
    with path.open("rb") as source:
        raw = source.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError("Company Facts JSON exceeds 20 MiB")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def report_paths(office):
    paths = ["review.inputs.json", "review.review.json", "SUMMARY.md"]
    if office:
        paths += ["review.review.docx", "review.review.xlsx", "review.xlsx-audit.json",
                  "review.artifacts.json"]
    return paths


async def create_review(request, output, *, synthetic=False, source_hash=None, office=True):
    review = verify_margin(**request, synthetic=synthetic)
    if source_hash:
        review["source_file_sha256"] = source_hash
    if office:
        if find_spec("arthera_doc_studio") is None:
            raise ValueError("Install Document Studio in the same environment, or use --json-only")
        workbook_amounts(review)
    output.mkdir(mode=0o700, exist_ok=False)
    dump(output / "review.inputs.json", request)
    dump(output / "review.review.json", review)
    if office:
        await export_artifacts(None, output, [("review", review)])
    filing = review["filing"] or {}
    lines = [
        "# Gross margin review", "", f"Source: {review['source']}.",
        "Source not independently authenticated.", "",
        f"- Fiscal period end: {review['period_end']}",
        f"- Evidence cutoff: {review['as_of']}",
        f"- Memo claim: {review['claimed_margin_pct']}%",
    ]
    if review["verified_margin_pct"] is None:
        lines.append(f"- Not verifiable: {review['reason']}. No calculated margin or difference.")
    else:
        lines.extend([
            f"- Calculated: {review['verified_margin_pct']}%",
            f"- Difference: {review['difference_pp']} percentage points",
        ])
    if filing:
        lines.append(f"- Filing: {filing['accession']} · filed {filing['filed']} · {filing['currency']}")
    lines.extend(["", "See the review JSON for amounts, source tags, formula and input hashes."])
    (output / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    dump(output / "manifest.json", {
        "schema": "aria.finance.review.v1",
        "status": review["status"],
        "files": {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
                  for name in report_paths(office)},
    })
    return review


def verify_bundle(output, office):
    receipt = output / "manifest.json"
    if output.is_symlink() or receipt.is_symlink():
        raise ValueError("Unexpected symbolic link in report bundle")
    manifest = json.loads(receipt.read_text(encoding="utf-8"))
    files = manifest["files"]
    if manifest["schema"] != "aria.finance.review.v1" or set(files) != set(report_paths(office)):
        raise ValueError("Invalid or incomplete report manifest")
    for name, digest in files.items():
        path = output / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Report artifact does not match its manifest: {name}")
    return json.loads((output / "review.review.json").read_text(encoding="utf-8"))


def serve(config):
    """Local stdio worker. Its only tool has no caller-controlled arguments."""
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    state = json.loads(config.read_text(encoding="utf-8"))
    output = Path(state.pop("output"))
    request = state.pop("request")
    server = FastMCP("Aria offline gross margin review")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                            idempotentHint=False, openWorldHint=False))
    async def work_build_finance_report() -> dict:
        """Compute the preconfigured review and write its structured result to the staging workspace."""
        try:
            result = await create_review(request, output, **state)
        except (OSError, ValueError, RuntimeError):
            return {"ok": False, "error": "The report could not be completed locally."}
        return {"ok": True, "status": result["status"], "manifest": "manifest.json"}

    server.run(transport="stdio")


def successful_aria_turn(stream):
    events = [json.loads(line) for line in stream if line.strip()]
    calls = [v for v in events if v.get("type") == "tool.started"]
    completed = [v for v in events if v.get("type") == "tool.completed"]
    turns = [v for v in events if v.get("type") == "turn.completed"]
    return (
        len(calls) == len(completed) == len(turns) == 1
        and calls[0].get("tool") == _ARIA_TOOL
        and calls[0].get("params") == {}
        and completed[0].get("tool") == _ARIA_TOOL
        and completed[0].get("success") is True
        and turns[0].get("status") == "ok"
    )


def run_aria(native, model, port, request, output, **options):
    if not re.fullmatch(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*"
                        r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?", model) or "cloud" in model.lower():
        raise ValueError("Use the exact non-cloud tag shown by ollama list")
    if not 1 <= port <= 65535:
        raise ValueError("Ollama port must be 1–65535")
    if not native.is_file():
        raise ValueError("Specify an installed aria-native executable")
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a new output directory")
    with tempfile.TemporaryDirectory(prefix="aria-finance-") as tmp:
        work = Path(tmp)
        home = work / "home"
        home.mkdir()
        workspace = work / "workspace"
        workspace.mkdir()
        (home / ".aria-code").mkdir()
        dump(home / ".aria-code" / "config.json", {
            "check_for_update_on_startup": False, "auto_save_sessions": False,
        })
        state = work / "review.json"
        staged = workspace / "verified-review"
        # Keep Office subprocesses and user-facing writes outside the agent's turn.
        dump(state, {"request": request, "output": str(staged), **options, "office": False})
        config = work / "mcp.json"
        dump(config, {"mcpServers": {"localfinance": {"command": sys.executable, "args": [
            "-I", "-m", "arthera_finance.review_cli", "_serve", str(state),
        ]}}})
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP",
                                          "TMPDIR", "LANG", "LC_ALL") if k in os.environ}
        endpoint = f"http://127.0.0.1:{port}"
        env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home),
                   ARIA_HOME=str(home), ARIA_SELF_MCP="0", ARIA_NATIVE_BINARY=str(native),
                   ARIA_MCP_EXTRA_CONFIG=str(config), OLLAMA_HOST=endpoint,
                   FINANCIAL_SERVICE_NETWORK="0", FINANCIAL_SERVICE_BROKERS_ENABLED="0",
                   ARTHERA_TRADING_ENABLED="0")
        prompt = f"Call {_ARIA_TOOL} using {{}} as arguments once, then state the tool result."
        cmd = [str(native), "-C", str(workspace), "exec", "--jsonl", prompt, "--", "--local",
               "--url", endpoint, "--model", "ollama/" + model, "--allow-tools", _ARIA_TOOL]
        with (work / "events.jsonl").open("w+", encoding="utf-8") as log:
            result = subprocess.run(cmd, env=env, cwd=workspace, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.DEVNULL, timeout=180, check=False)
            log.seek(0)
            if result.returncode or not successful_aria_turn(log):
                raise ValueError("Aria did not complete the single expected tool call. "
                                 "No successful Aria run is claimed; try the deterministic mode.")
        verified = verify_bundle(staged, False)
        expected = verify_margin(**request, synthetic=options["synthetic"])
        if options["source_hash"]:
            expected["source_file_sha256"] = options["source_hash"]
        if verified != expected:
            raise ValueError("Aria staging result did not match the deterministic verifier")
        asyncio.run(create_review(request, output, **options))
        return verify_bundle(output, options["office"])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == "_serve":
        return serve(Path(argv[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Run a synthetic sample, not a real filing")
    mode.add_argument("--facts", type=Path, help="Import a local SEC Company Facts JSON file")
    parser.add_argument("--cik")
    parser.add_argument("--period-end", help="Fiscal period end, YYYY-MM-DD")
    parser.add_argument("--as-of", help="Evidence cutoff date, YYYY-MM-DD")
    parser.add_argument("--claim", help="Claimed gross margin as a percentage, e.g. 68.00")
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--json-only", action="store_true", help="Do not require Document Studio")
    parser.add_argument("--aria-native", type=Path, help="Optional installed native Aria executable")
    parser.add_argument("--model", help="Ollama tag for optional Aria mode")
    parser.add_argument("--port", type=int, help="Local Ollama port; default 11434")
    args = parser.parse_args(argv)
    fields = [args.cik, args.period_end, args.as_of, args.claim]
    if args.demo and any(v is not None for v in fields):
        parser.error("The demo uses fixed synthetic inputs")
    if args.facts and not all(fields):
        parser.error("--facts requires --cik, --period-end, --as-of and --claim")
    if bool(args.aria_native) != bool(args.model) or (args.port is not None and not args.aria_native):
        parser.error("--aria-native and --model are required together; --port is optional")
    output = args.output.parent.resolve() / args.output.name
    try:
        facts, source_hash = load_facts(args.facts) if args.facts else (fixture(), None)
        fields = fields if args.facts else ["1", "2024-12-31", "2025-03-01", "68.00"]
        request = dict(zip(("expected_cik", "period_end", "as_of", "claimed_margin_pct"), fields))
        request["facts"] = facts
        options = {"synthetic": args.demo, "source_hash": source_hash, "office": not args.json_only}
        if args.aria_native:
            report = run_aria(args.aria_native.resolve(), args.model,
                              args.port if args.port is not None else 11434, request, output, **options)
        else:
            asyncio.run(create_review(request, output, **options))
            report = verify_bundle(output, options["office"])
    except subprocess.TimeoutExpired:
        parser.exit(1, "Review not completed: Aria and the local model timed out. "
                       "Try a faster tool-capable model or remove the Aria options.\n")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Review not completed: {exc}\n")
    if report["verified_margin_pct"] is None:
        print(f"Not verifiable: {report['reason']}")
    else:
        print(f"Claim {report['claimed_margin_pct']}%; calculated {report['verified_margin_pct']}%; "
              f"difference {report['difference_pp']} percentage points.")
    print(f"Review: {output / 'SUMMARY.md'}")


if __name__ == "__main__":
    main()

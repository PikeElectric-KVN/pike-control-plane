"""Aggregate pytest JUnit XMLs + Locust CSVs into qa/results/latest/summary.md.

Invoked by run.ps1 / run.sh after all phases complete. Fail-soft: missing
inputs just appear as 'n/a' rows so we don't lose the rest of the report.
"""
from __future__ import annotations

import argparse
import csv
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


def parse_junit(path: Path) -> dict:
    if not path.exists():
        return {
            "tests": "n/a", "failures": "n/a", "errors": "n/a",
            "xfailed": "n/a", "skipped": "n/a", "time": "n/a",
        }
    root = ET.parse(path).getroot()
    if root.tag == "testsuites":
        suites = list(root)
    else:
        suites = [root]
    tests = failures = errors = skipped = 0
    total_time = 0.0
    for s in suites:
        tests += int(s.attrib.get("tests", 0))
        failures += int(s.attrib.get("failures", 0))
        errors += int(s.attrib.get("errors", 0))
        skipped += int(s.attrib.get("skipped", 0))
        total_time += float(s.attrib.get("time", 0))

    # JUnit has no concept of an expected failure, so pytest reports every
    # xfail as `<skipped type="pytest.xfail">`. Rolling the two together would
    # put the suite's pinned open defects — each a runnable repro of a real
    # bug — in the same column as a test that had nothing to run against, which
    # is the one distinction the whole convention rests on. Separate them.
    xfailed = sum(
        1
        for s in suites
        for case in s.iter("testcase")
        for sk in case.findall("skipped")
        if sk.attrib.get("type", "").endswith("xfail")
    )
    return {
        "tests": tests,
        "failures": failures,
        "errors": errors,
        "xfailed": xfailed,
        "skipped": skipped - xfailed,
        "time": f"{total_time:.2f}s",
    }


def parse_playwright(path: Path) -> dict:
    """Counts from Playwright's JSON reporter.

    Walked recursively because `suites` nests — a file is a suite, a `describe`
    inside it is another, and only the innermost level carries `specs`. The
    status that matters is per *spec*, not per result: a spec that failed twice
    and passed on the third retry is a pass, and `spec.ok` is Playwright's own
    answer to that rather than something to re-derive from the attempt list.
    """
    if not path.exists():
        return {"tests": "n/a", "passed": "n/a", "failed": "n/a", "skipped": "n/a", "time": "n/a"}
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"tests": "n/a", "passed": "n/a", "failed": "n/a", "skipped": "n/a", "time": "n/a"}

    passed = failed = skipped = 0

    def walk(suite: dict) -> None:
        nonlocal passed, failed, skipped
        for spec in suite.get("specs", []):
            statuses = {t.get("status") for t in spec.get("tests", [])}
            if "skipped" in statuses and len(statuses) == 1:
                skipped += 1
            elif spec.get("ok"):
                passed += 1
            else:
                failed += 1
        for child in suite.get("suites", []):
            walk(child)

    for suite in report.get("suites", []):
        walk(suite)

    duration = report.get("stats", {}).get("duration")
    return {
        "tests": passed + failed + skipped,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "time": f"{duration / 1000:.2f}s" if isinstance(duration, (int, float)) else "n/a",
    }


def parse_locust_stats(path: Path) -> dict:
    if not path.exists():
        return {"requests": "n/a", "failures": "n/a", "p95_ms": "n/a"}
    requests = failures = 0
    p95 = 0.0
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("Name") == "Aggregated":
                requests = int(row.get("Request Count", 0) or 0)
                failures = int(row.get("Failure Count", 0) or 0)
                p95 = float(row.get("95%", 0) or 0)
                break
    return {"requests": requests, "failures": failures, "p95_ms": f"{p95:.0f}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True, help="Path to qa/results/latest")
    args = ap.parse_args()
    results_dir = Path(args.results)
    results_dir.mkdir(parents=True, exist_ok=True)

    backend = parse_junit(results_dir / "backend-junit.xml")
    security = parse_junit(results_dir / "security-junit.xml")
    perf = parse_locust_stats(results_dir / "performance-stats_stats.csv")
    e2e = parse_playwright(results_dir / "e2e-results.json")

    summary_path = results_dir / "summary.md"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines: list[str] = []
    lines.append("# QA Run Summary")
    lines.append(f"_Generated: {now}_")
    lines.append("")
    lines.append("| Suite | Tests | Failures | Errors | XFailed | Skipped | Time |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    lines.append(f"| Backend (per API route module) | {backend['tests']} | {backend['failures']} | {backend['errors']} | {backend['xfailed']} | {backend['skipped']} | {backend['time']} |")
    lines.append(f"| Security regression | {security['tests']} | {security['failures']} | {security['errors']} | {security['xfailed']} | {security['skipped']} | {security['time']} |")
    lines.append(f"| E2E (Playwright) | {e2e['tests']} | {e2e['failed']} | — | — | {e2e['skipped']} | {e2e['time']} |")
    lines.append("")
    lines.append(
        "_XFailed = open defects pinned with `@pytest.mark.xfail(strict=True)`. "
        "They are expected, they are not skips, and a fix turns one red (xpass) "
        "rather than quietly green — see `qa/README.md`._"
    )
    lines.append("")
    lines.append("## E2E (Playwright)")
    lines.append(f"- Passed: **{e2e['passed']}**, failed: **{e2e['failed']}**, skipped: **{e2e['skipped']}**")
    lines.append("- Browser traces and screenshots: [e2e-report/index.html](./e2e-report/index.html)")
    lines.append("")
    lines.append("## Performance Smoke (Locust)")
    lines.append(f"- Aggregated requests: **{perf['requests']}**")
    lines.append(f"- Aggregated failures: **{perf['failures']}**")
    lines.append(f"- Aggregated p95: **{perf['p95_ms']} ms**")
    lines.append("")
    lines.append("## Artifacts")
    for name, rel in [
        ("Backend pytest report", "backend-report.html"),
        ("Backend JUnit XML", "backend-junit.xml"),
        ("Security pytest report", "security-report.html"),
        ("Security JUnit XML", "security-junit.xml"),
        ("Playwright HTML report", "e2e-report/index.html"),
        ("Playwright JSON results", "e2e-results.json"),
        ("Locust HTML report", "performance-report.html"),
        ("Locust stats CSV", "performance-stats_stats.csv"),
    ]:
        path = results_dir / rel
        marker = "✅" if path.exists() else "❌"
        lines.append(f"- {marker} [{name}](./{rel})")

    summary_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

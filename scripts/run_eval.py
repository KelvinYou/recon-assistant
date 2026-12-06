#!/usr/bin/env python3
"""Run the golden cases end to end and write an eval report.

Scores two things per case: the decision (from code, must be exact) and the
explanation (citations, required and forbidden phrases), with latency and cost.
Exits 1 if any case fails, so it can gate CI.

    python3 scripts/run_eval.py                       # template baseline, free
    python3 scripts/run_eval.py --explainer claude    # needs the anthropic SDK and credentials
"""
from __future__ import annotations

import argparse
import statistics
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recon.explain import ClaudeExplainer, TemplateExplainer  # noqa: E402
from recon.harness import load, run_all  # noqa: E402


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def render(results, explainer_name: str, run_date: str) -> str:
    n = len(results)
    decisions = sum(r.decision_ok for r in results)
    explained = sum(not r.explanation_misses for r in results)
    passed = sum(r.ok for r in results)
    latencies = [r.explanation.latency_ms for r in results]
    cost = sum(r.explanation.cost_usd for r in results)
    tokens_in = sum(r.explanation.input_tokens for r in results)
    tokens_out = sum(r.explanation.output_tokens for r in results)
    status = "OK" if passed == n else "Critical"

    out = [
        f"# Eval report — {explainer_name} — {run_date}",
        "",
        f"[Status: {status}] {passed}/{n} cases pass both the decision and the explanation.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Decisions exact | {decisions}/{n} |",
        f"| Explanations pass | {explained}/{n} |",
        f"| Latency p50 / p95 / max | {statistics.median(latencies):.2f} / {_pct(latencies, 0.95):.2f} / {max(latencies):.2f} ms |",
        f"| Tokens in / out | {tokens_in} / {tokens_out} |",
        f"| Total cost | ${cost:.4f} (${cost / n:.4f} per case) |",
        "",
        "## Per case",
        "",
        "| Case | Decision | Explanation | Latency ms | Tokens in/out | Cost USD | Misses |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        e = r.explanation
        misses = "; ".join(r.decision_diffs + r.explanation_misses) or "—"
        out.append(f"| {r.case_id} | {'pass' if r.decision_ok else 'FAIL'} | "
                   f"{'pass' if not r.explanation_misses else 'FAIL'} | {e.latency_ms:.2f} | "
                   f"{e.input_tokens}/{e.output_tokens} | {e.cost_usd:.4f} | {misses} |")
    out += ["", "## Explanations", ""]
    for r in results:
        out += [f"### {r.case_id}", "", r.explanation.text or "_(empty: refusal or no text)_", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--explainer", choices=["template", "claude"], default="template")
    parser.add_argument("--model", default="claude-opus-5-5")
    parser.add_argument("--effort", default="low", choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--report", type=Path, help="where to write the Markdown report "
                        "(default evals/reports/<date>-<explainer>.md)")
    args = parser.parse_args(argv)

    explainer = TemplateExplainer() if args.explainer == "template" else ClaudeExplainer(args.model, args.effort)
    results = run_all(load(), explainer)
    run_date = date.today().isoformat()
    report = args.report or ROOT / "evals" / "reports" / f"{run_date}-{args.explainer}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(render(results, explainer.name, run_date) + "\n", encoding="utf-8")

    for r in results:
        if not r.ok:
            print(f"[Status: Critical] {r.case_id}: " + "; ".join(r.decision_diffs + r.explanation_misses))
    passed = sum(r.ok for r in results)
    print(f"[Status: {'OK' if passed == len(results) else 'Critical'}] {passed}/{len(results)} cases pass "
          f"({explainer.name}); report: {report.relative_to(ROOT) if report.is_relative_to(ROOT) else report}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

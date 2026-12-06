"""Score the matcher (and optionally an explainer) against the golden cases."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .explain import Explanation, build_facts
from .matcher import reconcile

CASES = Path(__file__).resolve().parents[1] / "evals" / "golden_cases.yaml"


def load(path: Path = CASES) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _norm_match(m: dict) -> tuple:
    return (tuple(sorted(m["bank"])), tuple(sorted(m["ledger"])), m["rule"], m.get("adjustment_minor", 0))


def _norm_sug(s: dict) -> tuple:
    return (tuple(sorted(s["bank"])), tuple(sorted(s["ledger"])), s["reason"], s.get("variance_minor", 0))


def compare(expected: dict, actual: dict) -> list[str]:
    """Every decision code owns must equal the golden answer exactly."""
    diffs: list[str] = []
    checks = {
        "matches": (sorted(map(_norm_match, expected["matches"])), sorted(map(_norm_match, actual["matches"]))),
        "unmatched_bank": (sorted(expected["unmatched_bank"]), sorted(actual["unmatched_bank"])),
        "unmatched_ledger": (sorted(expected["unmatched_ledger"]), sorted(actual["unmatched_ledger"])),
        "suggestions": (sorted(map(_norm_sug, expected.get("suggestions", []))), sorted(map(_norm_sug, actual["suggestions"]))),
        "route": (expected["route"], actual["route"]),
        "review_reasons": (sorted(expected.get("review_reasons", [])), sorted(actual["review_reasons"])),
    }
    for name, (want, got) in checks.items():
        if want != got:
            diffs.append(f"{name}: expected {want}, got {got}")
    return diffs


def score_explanation(expected: dict, text: str) -> list[str]:
    """Misses against the case's explanation contract; empty means it passes."""
    misses: list[str] = []
    lower = text.lower()
    for line_id in expected.get("must_cite", []):
        if not re.search(rf"\b{re.escape(line_id)}\b", text):
            misses.append(f"does not cite {line_id}")
    for phrase in expected.get("must_mention", []):
        if phrase.lower() not in lower:
            misses.append(f"does not mention {phrase!r}")
    for phrase in expected.get("must_not_mention", []):
        if phrase.lower() in lower:
            misses.append(f"says forbidden {phrase!r}")
    return misses


@dataclass
class CaseResult:
    case_id: str
    decision_diffs: list[str]
    result: dict
    explanation: Explanation | None = None
    explanation_misses: list[str] = field(default_factory=list)

    @property
    def decision_ok(self) -> bool:
        return not self.decision_diffs

    @property
    def ok(self) -> bool:
        return self.decision_ok and not self.explanation_misses


def run_case(case: dict, defaults: dict, explainer=None) -> CaseResult:
    cfg = {**defaults, **case.get("config", {})}
    inp = case["input"]
    result = reconcile(inp["bank"], inp.get("ledger", []), inp.get("fx", []), cfg).as_dict()
    out = CaseResult(case["id"], compare(case["expected"], result), result)
    if explainer is not None:
        out.explanation = explainer.explain(build_facts(inp, result, cfg))
        out.explanation_misses = score_explanation(case["expected"].get("explanation", {}), out.explanation.text)
    return out


def run_all(document: dict | None = None, explainer=None) -> list[CaseResult]:
    document = document or load()
    return [run_case(case, document["defaults"], explainer) for case in document["cases"]]

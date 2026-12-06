"""Score the matcher (and optionally an explainer) against the golden cases."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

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


@dataclass
class CaseResult:
    case_id: str
    decision_diffs: list[str]
    result: dict
    explanation: dict | None = None
    explanation_misses: list[str] = field(default_factory=list)

    @property
    def decision_ok(self) -> bool:
        return not self.decision_diffs


def run_case(case: dict, defaults: dict) -> CaseResult:
    cfg = {**defaults, **case.get("config", {})}
    inp = case["input"]
    result = reconcile(inp["bank"], inp.get("ledger", []), inp.get("fx", []), cfg).as_dict()
    return CaseResult(case["id"], compare(case["expected"], result), result)


def run_all(document: dict | None = None) -> list[CaseResult]:
    document = document or load()
    return [run_case(case, document["defaults"]) for case in document["cases"]]

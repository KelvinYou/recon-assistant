#!/usr/bin/env python3
"""Check that the golden reconciliation cases are internally consistent.

A golden set with a wrong expected answer is worse than no golden set: the
harness will "pass" a broken matcher. This script re-derives every expected
match from the case's own input and fails loudly on any disagreement.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

DEFAULT_CASES = Path(__file__).resolve().parents[1] / "evals" / "golden_cases.yaml"
RULES = {"exact", "date_lag", "fee", "split", "fx", "installments_rounding"}
ROUTES = {"auto", "review"}
REVIEW_REASONS = {
    "fee_variance", "partial_payment", "possible_duplicate", "ambiguous_candidates",
    "reference_near_match", "missing_fx_rate", "open_ledger_item", "no_counterpart",
    "amount_only_match", "fx_variance", "overpayment", "outside_date_window",
}
CONFIG_KEYS = {
    "date_window_days", "fee_bps", "fx_tolerance_bps", "rounding_tolerance_minor", "max_rate_age_days",
    "fee_variance_max_multiple",
}


def _sum(lines: list[dict]) -> int:
    return sum(line["amount_minor"] for line in lines)


def _fx_rate(fx: list[dict], base: str, quote: str, on: date, max_age: int) -> Decimal | None:
    usable = [
        r for r in fx
        if r["base"] == base and r["quote"] == quote and 0 <= (on - r["date"]).days <= max_age
    ]
    if not usable:
        return None
    return Decimal(str(max(usable, key=lambda r: r["date"])["rate"]))


def check_match(match: dict, bank: dict, ledger: dict, fx: list[dict], cfg: dict) -> list[str]:
    errors: list[str] = []
    b = [bank[i] for i in match["bank"]]
    l = [ledger[i] for i in match["ledger"]]
    rule = match["rule"]
    if rule not in RULES:
        return [f"unknown rule {rule!r}"]
    gap = max(abs((x["date"] - y["date"]).days) for x in b for y in l)
    if gap > cfg["date_window_days"]:
        errors.append(f"dates {gap} days apart exceed the {cfg['date_window_days']}-day window")
    if rule == "exact" and gap != 0:
        errors.append("rule exact needs identical dates; use date_lag")
    if rule == "date_lag" and gap == 0:
        errors.append("rule date_lag needs differing dates; use exact")
    currencies = {x["currency"] for x in b} | {y["currency"] for y in l}
    if rule != "fx" and len(currencies) != 1:
        errors.append(f"mixed currencies {sorted(currencies)} need rule fx")
    diff = _sum(l) - _sum(b)
    adjustment = match.get("adjustment_minor", 0)
    if rule in {"exact", "date_lag", "split"} and diff != 0:
        errors.append(f"amounts differ by {diff} minor units")
    if rule == "split" and len(b) + len(l) < 3:
        errors.append("rule split needs one line on one side and several on the other")
    if rule == "fee":
        fee = int((Decimal(_sum(l)) * cfg["fee_bps"] / 10000).quantize(Decimal(1), ROUND_HALF_UP))
        if diff != fee or adjustment != fee:
            errors.append(f"fee should be {fee}, gap is {diff}, adjustment says {adjustment}")
    if rule == "installments_rounding":
        if abs(diff) > cfg["rounding_tolerance_minor"] or adjustment != abs(diff):
            errors.append(f"rounding gap {diff} vs tolerance {cfg['rounding_tolerance_minor']}, adjustment {adjustment}")
    if rule == "fx":
        if len(b) != 1 or len(l) != 1:
            return errors + ["rule fx is one-to-one"]
        rate = _fx_rate(fx, b[0]["currency"], l[0]["currency"], l[0]["date"], cfg["max_rate_age_days"])
        if rate is None:
            return errors + ["no usable FX rate for an fx match"]
        converted = int((Decimal(b[0]["amount_minor"]) * rate).quantize(Decimal(1), ROUND_HALF_UP))
        gap_minor = abs(l[0]["amount_minor"] - converted)
        if gap_minor * 10000 > l[0]["amount_minor"] * cfg["fx_tolerance_bps"]:
            errors.append(f"converted {converted} vs ledger {l[0]['amount_minor']} exceeds tolerance")
        if adjustment != gap_minor:
            errors.append(f"fx adjustment should be {gap_minor}, says {adjustment}")
    return errors


def check_case(case: dict, defaults: dict) -> list[str]:
    errors: list[str] = []
    cfg = {**defaults, **case.get("config", {})}
    unknown = set(case.get("config", {})) - CONFIG_KEYS
    if unknown:
        errors.append(f"unknown config keys {sorted(unknown)}")
    inp, exp = case["input"], case["expected"]
    bank = {line["id"]: line for line in inp["bank"]}
    ledger = {line["id"]: line for line in inp.get("ledger", [])}
    fx = inp.get("fx", [])
    for line in [*bank.values(), *ledger.values()]:
        if not isinstance(line["amount_minor"], int):
            errors.append(f"{line['id']}: amount_minor must be an integer")
        if len(line["currency"]) != 3:
            errors.append(f"{line['id']}: currency must be a 3-letter code")

    seen_bank: list[str] = []
    seen_ledger: list[str] = []
    for match in exp["matches"]:
        missing = [i for i in match["bank"] if i not in bank] + [i for i in match["ledger"] if i not in ledger]
        if missing:
            errors.append(f"match cites unknown ids {missing}")
            continue
        errors += [f"match {match['bank']}->{match['ledger']}: {e}" for e in check_match(match, bank, ledger, fx, cfg)]
        seen_bank += match["bank"]
        seen_ledger += match["ledger"]
    seen_bank += exp["unmatched_bank"]
    seen_ledger += exp["unmatched_ledger"]
    if sorted(seen_bank) != sorted(bank):
        errors.append(f"bank ids must each appear once: got {sorted(seen_bank)}, input {sorted(bank)}")
    if sorted(seen_ledger) != sorted(ledger):
        errors.append(f"ledger ids must each appear once: got {sorted(seen_ledger)}, input {sorted(ledger)}")

    for sug in exp.get("suggestions", []):
        if not set(sug["bank"]) <= set(exp["unmatched_bank"]) or not set(sug["ledger"]) <= set(exp["unmatched_ledger"]):
            errors.append("suggestions may only pair unmatched lines")
        if sug["reason"] not in REVIEW_REASONS:
            errors.append(f"unknown suggestion reason {sug['reason']!r}")

    route = exp["route"]
    reasons = exp.get("review_reasons", [])
    if route not in ROUTES:
        errors.append(f"unknown route {route!r}")
    elif route == "auto" and (exp["unmatched_bank"] or exp["unmatched_ledger"] or exp.get("suggestions") or reasons):
        errors.append("route auto requires no unmatched lines, suggestions or review reasons")
    elif route == "review" and not reasons:
        errors.append("route review requires at least one review reason")
    if not set(reasons) <= REVIEW_REASONS:
        errors.append(f"unknown review reasons {sorted(set(reasons) - REVIEW_REASONS)}")

    cites = exp.get("explanation", {}).get("must_cite", [])
    if not cites:
        errors.append("explanation.must_cite is empty")
    if set(cites) - set(bank) - set(ledger):
        errors.append(f"explanation cites unknown ids {sorted(set(cites) - set(bank) - set(ledger))}")
    if not case.get("guards_against"):
        errors.append("guards_against is required: name the failure this case prevents")
    return errors


def validate(document: dict) -> list[str]:
    defaults = document["defaults"]
    errors: list[str] = []
    ids = [case["id"] for case in document["cases"]]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        errors.append(f"duplicate case id {dup}")
    for case in document["cases"]:
        errors += [f"{case['id']}: {e}" for e in check_case(case, defaults)]
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_CASES)
    args = parser.parse_args(argv)
    document = yaml.safe_load(args.path.read_text(encoding="utf-8"))
    errors = validate(document)
    for error in errors:
        print(f"[Status: Critical] {error}")
    if errors:
        return 1
    print(f"[Status: OK] {len(document['cases'])} golden cases are internally consistent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

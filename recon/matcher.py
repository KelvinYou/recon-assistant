"""Deterministic bank-to-ledger matcher.

Code owns every money decision here: which lines match, by which rule, and
whether the batch can post automatically. The model only explains the result
(see explain.py). Amounts are integer minor units throughout.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9-]*[A-Z0-9]")
# Characters people and OCR swap inside references: letter O / zero, I / L / one.
_CONFUSABLE = str.maketrans({"O": "0", "I": "1", "L": "1"})


@dataclass
class Result:
    matches: list[dict] = field(default_factory=list)
    unmatched_bank: list[str] = field(default_factory=list)
    unmatched_ledger: list[str] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    # One entry per reason per set of lines: which lines a reviewer should look at, and why.
    notes: list[dict] = field(default_factory=list)

    @property
    def route(self) -> str:
        return "review" if self.unmatched_bank or self.unmatched_ledger or self.review_reasons else "auto"

    def as_dict(self) -> dict:
        return {
            "matches": self.matches,
            "unmatched_bank": self.unmatched_bank,
            "unmatched_ledger": self.unmatched_ledger,
            "suggestions": self.suggestions,
            "route": self.route,
            "review_reasons": self.review_reasons,
            "notes": self.notes,
        }


def _tokens(line: dict) -> list[str]:
    text = f"{line.get('reference') or ''} {line.get('memo') or ''}".upper()
    return list(dict.fromkeys(_TOKEN.findall(text)))


def _looks_like_reference(token: str) -> bool:
    return len(token) >= 5 and any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def _near(a: str, b: str) -> bool:
    if a == b:
        return False
    if a.translate(_CONFUSABLE) == b.translate(_CONFUSABLE):
        return True
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def _sign(amount: int) -> int:
    return (amount > 0) - (amount < 0)


def _fee(gross: int, cfg: dict) -> int:
    return int((Decimal(gross) * cfg["fee_bps"] / 10000).quantize(Decimal(1), ROUND_HALF_UP))


def fx_rate(fx: list[dict], base: str, quote: str, on: date, max_age_days: int) -> Decimal | None:
    usable = [
        r for r in fx
        if r["base"] == base and r["quote"] == quote and 0 <= (on - r["date"]).days <= max_age_days
    ]
    if not usable:
        return None
    return Decimal(str(max(usable, key=lambda r: r["date"])["rate"]))


def _in_window(bank: list[dict], ledger: list[dict], cfg: dict) -> bool:
    return all(abs((b["date"] - l["date"]).days) <= cfg["date_window_days"] for b in bank for l in ledger)


def try_match(bank: list[dict], ledger: list[dict], fx: list[dict], cfg: dict) -> dict | None:
    """Return a match record if these lines reconcile under one rule, else None."""
    if not bank or not ledger or not _in_window(bank, ledger, cfg):
        return None
    ids = {"bank": [b["id"] for b in bank], "ledger": [l["id"] for l in ledger]}
    currencies = {b["currency"] for b in bank} | {l["currency"] for l in ledger}
    if len(currencies) > 1:
        if len(bank) != 1 or len(ledger) != 1:
            return None
        rate = fx_rate(fx, bank[0]["currency"], ledger[0]["currency"], ledger[0]["date"], cfg["max_rate_age_days"])
        if rate is None:
            return None
        converted = int((Decimal(bank[0]["amount_minor"]) * rate).quantize(Decimal(1), ROUND_HALF_UP))
        gap = abs(ledger[0]["amount_minor"] - converted)
        if gap * 10000 <= abs(ledger[0]["amount_minor"]) * cfg["fx_tolerance_bps"]:
            return {**ids, "rule": "fx", "adjustment_minor": gap}
        return None
    diff = sum(l["amount_minor"] for l in ledger) - sum(b["amount_minor"] for b in bank)
    if diff == 0:
        if len(bank) + len(ledger) >= 3:
            return {**ids, "rule": "split"}
        same_day = all(b["date"] == l["date"] for b in bank for l in ledger)
        return {**ids, "rule": "exact" if same_day else "date_lag"}
    gross = sum(l["amount_minor"] for l in ledger)
    if len(bank) == 1 and gross > 0 and diff == _fee(gross, cfg):
        return {**ids, "rule": "fee", "adjustment_minor": diff}
    if len(bank) > 1 and len(ledger) == 1 and abs(diff) <= cfg["rounding_tolerance_minor"]:
        return {**ids, "rule": "installments_rounding", "adjustment_minor": abs(diff)}
    return None


def _same_line(a: dict, b: dict) -> bool:
    keys = ("date", "amount_minor", "currency", "reference", "memo")
    return all(a.get(k) == b.get(k) for k in keys)


def reconcile(bank: list[dict], ledger: list[dict], fx: list[dict], cfg: dict) -> Result:
    by_bank = {b["id"]: b for b in bank}
    by_ledger = {l["id"]: l for l in ledger}
    open_bank = list(by_bank)
    open_ledger = list(by_ledger)
    result = Result()
    reasons: list[str] = []
    accounted: set[str] = set()  # ledger lines tied to some bank line, matched or not

    def add_reason(reason: str, bank_ids=(), ledger_ids=()) -> None:
        if reason not in reasons:
            reasons.append(reason)
        note = {"reason": reason, "bank": list(bank_ids), "ledger": list(ledger_ids)}
        if note not in result.notes:
            result.notes.append(note)

    def record(match: dict) -> None:
        result.matches.append(match)
        for i in match["bank"]:
            open_bank.remove(i)
        for i in match["ledger"]:
            open_ledger.remove(i)

    ref_index: dict[str, list[str]] = {}
    for l in ledger:
        if l.get("reference"):
            ref_index.setdefault(str(l["reference"]).upper(), []).append(l["id"])

    refs: dict[str, tuple[str, ...]] = {}
    for b in bank:
        linked = [
            lid for tok in _tokens(b) for lid in ref_index.get(tok, [])
            if _sign(by_ledger[lid]["amount_minor"]) == _sign(b["amount_minor"])
        ]
        refs[b["id"]] = tuple(dict.fromkeys(linked))

    # Pass 1: bank lines that name ledger references, grouped by the set they name.
    groups: dict[tuple[str, ...], list[str]] = {}
    for bid, lids in refs.items():
        if lids:
            groups.setdefault(lids, []).append(bid)
    for lids, bids in groups.items():
        accounted.update(lids)
        if any(lid not in open_ledger for lid in lids):
            continue
        lines = [by_ledger[lid] for lid in lids]
        single = next((m for bid in bids if (m := try_match([by_bank[bid]], lines, fx, cfg))), None)
        if single:
            record(single)
            first = by_bank[single["bank"][0]]
            for bid in bids:
                if bid in open_bank:
                    if _same_line(by_bank[bid], first):
                        add_reason("possible_duplicate", [bid, first["id"]], single["ledger"])
                    else:
                        add_reason("no_counterpart", [bid])
            continue
        if len(bids) > 1:
            group = try_match([by_bank[bid] for bid in bids], lines, fx, cfg)
            if group:
                record(group)
                continue
        _classify(bids, lids, by_bank, by_ledger, fx, cfg, result, add_reason)

    # Pass 2: bank lines that name no known reference.
    candidates: set[str] = set()
    for bid in [b for b in open_bank if not refs[b]]:
        b = by_bank[bid]
        pool = [
            by_ledger[lid] for lid in open_ledger
            if lid not in accounted and by_ledger[lid]["currency"] == b["currency"]
            and abs((by_ledger[lid]["date"] - b["date"]).days) <= cfg["date_window_days"]
        ]
        near = [
            l for l in pool if l.get("reference")
            and any(_looks_like_reference(t) and _near(t, str(l["reference"]).upper()) for t in _tokens(b))
            and l["amount_minor"] == b["amount_minor"]
        ]
        if len(near) == 1:
            result.suggestions.append({"bank": [bid], "ledger": [near[0]["id"]], "reason": "reference_near_match",
                                       "variance_minor": 0})
            accounted.add(near[0]["id"])
            add_reason("reference_near_match", [bid], [near[0]["id"]])
            continue
        same_amount = [l for l in pool if l["amount_minor"] == b["amount_minor"]]
        if len(same_amount) == 1:
            result.suggestions.append({"bank": [bid], "ledger": [same_amount[0]["id"]], "reason": "amount_only_match",
                                       "variance_minor": 0})
            accounted.add(same_amount[0]["id"])
            add_reason("amount_only_match", [bid], [same_amount[0]["id"]])
        elif len(same_amount) > 1:
            candidates.update(l["id"] for l in same_amount)
            add_reason("ambiguous_candidates", [bid], [l["id"] for l in same_amount])
        else:
            add_reason("no_counterpart", [bid])

    # Pass 3: ledger lines nothing on the statement points to.
    orphans = [lid for lid in open_ledger if lid not in accounted and lid not in candidates]
    if orphans:
        add_reason("open_ledger_item", (), orphans)

    result.unmatched_bank = open_bank
    result.unmatched_ledger = open_ledger
    result.review_reasons = reasons
    return result


def _classify(bids, lids, by_bank, by_ledger, fx, cfg, result: Result, add_reason) -> None:
    """Explain why referenced lines did not reconcile, as a suggestion for a human."""
    b_lines = [by_bank[i] for i in bids]
    l_lines = [by_ledger[i] for i in lids]
    pair = {"bank": list(bids), "ledger": list(lids)}
    if {b["currency"] for b in b_lines} != {l["currency"] for l in l_lines}:
        if len(b_lines) == 1 and len(l_lines) == 1 and fx_rate(
            fx, b_lines[0]["currency"], l_lines[0]["currency"], l_lines[0]["date"], cfg["max_rate_age_days"]
        ) is None:
            add_reason("missing_fx_rate", bids, lids)
        else:
            add_reason("fx_variance", bids, lids)
        return
    paid = sum(b["amount_minor"] for b in b_lines)
    owed = sum(l["amount_minor"] for l in l_lines)
    if paid == owed and not _in_window(b_lines, l_lines, cfg):
        result.suggestions.append({**pair, "reason": "outside_date_window", "variance_minor": 0})
        add_reason("outside_date_window", bids, lids)
    elif 0 < paid < owed:
        fee = _fee(owed, cfg)
        deficit = owed - paid
        if deficit <= cfg["fee_variance_max_multiple"] * fee:
            result.suggestions.append({**pair, "reason": "fee_variance", "variance_minor": (owed - fee) - paid})
            add_reason("fee_variance", bids, lids)
        else:
            result.suggestions.append({**pair, "reason": "partial_payment", "variance_minor": deficit})
            add_reason("partial_payment", bids, lids)
    elif paid > owed > 0:
        result.suggestions.append({**pair, "reason": "overpayment", "variance_minor": paid - owed})
        add_reason("overpayment", bids, lids)
    else:
        add_reason("no_counterpart", bids, lids)

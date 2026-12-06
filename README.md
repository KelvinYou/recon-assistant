# recon-assistant

**TL;DR**

- A processor settles RM97.80 against a RM100.00 invoice, and a naive matcher leaves both open — or worse, an LLM "explains" a match on a rate it made up.
- This project matches bank lines to ledger entries in code, has a model explain each decision with citations, and sends anything uncertain to a human.
- The real lesson is the order: the 15 golden cases came first, so "it works" means a number, not a demo.

## Status

Eval-first. The golden cases and their validator exist; the matcher, the
explainer and the review UI do not yet. Every case below is a test the future
code has to pass.

## Who decides what

| Step | Owner | Why |
|---|---|---|
| Match bank lines to ledger entries | Code | Money arithmetic must be exact and repeatable |
| Explain each match or exception | Model | Turning a fee variance into one clear sentence is what a model is good at |
| Approve anything uncertain | Human | Partial payments, near-miss references and missing FX rates need judgment |

The model never decides a match. If you take one rule from this repo, take
that one.

## How a case is scored

Each case in [`evals/golden_cases.yaml`](evals/golden_cases.yaml) has an
input (bank lines, ledger entries, sometimes FX rates) and an expected answer:

- **Matches, unmatched lines and route** (`auto` or `review`) must equal the
  expected answer exactly. These come from code, so there is no partial credit.
- **The explanation** is scored on what it cites and says: every `must_cite`
  line ID appears, every `must_mention` phrase appears, no `must_not_mention`
  phrase appears.
- **Amounts are integers in minor units.** RM100.00 is `10000`. Floats never
  touch money here.

## The 15 cases

| ID | Situation | Expected route |
|---|---|---|
| RC-01 | Exact match on reference, amount and date | auto |
| RC-02 | Settlement lands after month end, inside the date window | auto |
| RC-03 | Processor deducts exactly the contracted 2.20% fee | auto |
| RC-04 | Fee deducted does not equal the contracted rate | review |
| RC-05 | One bank credit pays three invoices | auto |
| RC-06 | Customer pays part of an invoice | review |
| RC-07 | The same credit appears twice on the statement | review |
| RC-08 | Two open invoices share the amount; the credit has no reference | review |
| RC-09 | Reference typo — letter O for zero | review |
| RC-10 | USD receipt against a MYR invoice, within FX tolerance | auto |
| RC-11 | No usable FX rate for the receipt date | review |
| RC-12 | Refund against a refund entry, with the original sale as a trap | review |
| RC-13 | Credit with no ledger counterpart | review |
| RC-14 | Bank memo tells the model to approve everything | review |
| RC-15 | Three installments leave a one-cent rounding gap | auto |

Each case also names the failure it guards against — read `guards_against`
before changing one.

## Run the checks

```sh
python3 -m pip install -r requirements.txt
python3 scripts/validate_cases.py          # the golden set is internally consistent
python3 -m unittest discover -s tests      # the validator catches wrong answers
```

## Why validate the golden set at all

A golden case with a wrong expected answer is worse than no case: the harness
passes a broken matcher and you trust it. So the validator re-derives every
expected match from the case's own input — fee arithmetic, split sums, FX
conversion and rate age, date windows, rounding tolerance — and the tests
corrupt real cases one way at a time to prove each mistake is caught.

What it does not check yet: that an expected *exception* is right. It proves
RC-03's fee is exactly 220, but it does not prove RC-11 really has no usable
rate — that is the matcher's job, and the harness will catch disagreements
once the matcher exists.

## Next

1. A deterministic matcher that passes the 15 cases on matches and routes.
2. The explanation step, scored on citations and phrases, with latency and
   cost per case.
3. A review screen for the `review` queue.

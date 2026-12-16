"""Score an extractor against the sample invoices, field by field.

    python evals/run.py                                  # offline rules baseline, free
    python evals/run.py --extractor claude               # needs ANTHROPIC_API_KEY; costs money
    python evals/run.py --extractor claude --model claude-sonnet-5-5 --min-accuracy 0.97

Each invoice is scored on its header fields (number, dates, supplier, VAT ID, IBAN, PO, currency,
totals), the number of lines, and six fields per line. Exits 1 when overall accuracy is below
--min-accuracy, so CI can use it as a gate. Results go to evals/results/<extractor>.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "extractor"))

from app.checks import normalize  # noqa: E402
from app.errors import ExtractionError, TransientError  # noqa: E402

HEADER = [
    "invoiceNumber", "invoiceDate", "dueDate", "supplierName", "supplierVatId", "supplierIban",
    "poNumber", "currency", "netTotal", "vatTotal", "grossTotal",
]  # fmt: skip
LINE = ["sku", "description", "quantity", "unitPrice", "vatRate", "netAmount"]
NUMERIC = {"netTotal", "vatTotal", "grossTotal", "quantity", "unitPrice", "vatRate", "netAmount"}


def same(field: str, expected, actual) -> bool:
    if expected is None or actual is None:
        return expected is actual
    if field in NUMERIC:
        try:
            return Decimal(str(expected)) == Decimal(str(actual))
        except InvalidOperation:
            return False
    squash = lambda s: re.sub(r"\s+", " ", str(s)).strip().casefold()  # noqa: E731
    return squash(expected) == squash(actual)


def score(truth: dict, got: dict | None) -> list[tuple[str, bool, object, object]]:
    """(field, correct, expected, actual) for every scored field."""
    got = got or {}
    rows = [(f, same(f, truth[f], got.get(f)), truth[f], got.get(f)) for f in HEADER]
    got_lines = got.get("lines") or []
    rows.append(("lineCount", len(got_lines) == len(truth["lines"]), len(truth["lines"]), len(got_lines)))
    for i, line in enumerate(truth["lines"]):
        actual = got_lines[i] if i < len(got_lines) else {}
        rows += [(f"lines[].{f}", same(f, line[f], actual.get(f)), line[f], actual.get(f)) for f in LINE]
    return rows


def make_extractor(kind: str, model: str | None):
    if kind == "rules":
        from app.rules import RulesExtractor

        return RulesExtractor()
    from app.claude import ClaudeExtractor
    from app.main import DEFAULT_MODEL

    return ClaudeExtractor(model=model or DEFAULT_MODEL)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--extractor", choices=["rules", "claude"], default="rules")
    parser.add_argument("--model", help="Claude model id (default: the service default)")
    parser.add_argument("--min-accuracy", type=float, default=0.95)
    parser.add_argument("--only", help="run only cases whose id contains this text")
    args = parser.parse_args()

    extractor = make_extractor(args.extractor, args.model)
    cases = sorted(p.stem for p in (ROOT / "invoices").glob("*.pdf") if not args.only or args.only in p.stem)
    results, per_field, failures = [], Counter(), Counter()
    total = correct = 0

    print(f"{'case':32} {'fields':>6} {'right':>6} {'score':>7}")
    for case_id in cases:
        truth = json.loads((ROOT / "invoices" / f"{case_id}.json").read_text("utf-8"))
        error = None
        try:
            invoice = normalize(extractor.extract((ROOT / "invoices" / f"{case_id}.pdf").read_bytes()).invoice)
            got = invoice.model_dump(mode="json", by_alias=True)
        except (ExtractionError, TransientError) as err:
            got, error = None, str(err)
        rows = score(truth, got)
        right = sum(ok for _, ok, _, _ in rows)
        total += len(rows)
        correct += right
        for field, ok, _, _ in rows:
            per_field[field] += 1
            if not ok:
                failures[field] += 1
        misses = [{"field": f, "expected": e, "actual": a} for f, ok, e, a in rows if not ok]
        results.append({"case": case_id, "fields": len(rows), "correct": right, "error": error, "misses": misses})
        flag = f"  ERROR: {error}" if error else ""
        print(f"{case_id:32} {len(rows):6} {right:6} {right / len(rows):7.1%}{flag}")
        for miss in misses[:4]:
            print(f"    {miss['field']}: expected {miss['expected']!r}, got {miss['actual']!r}")

    accuracy = correct / total if total else 0.0
    print(f"\n{args.extractor}{' / ' + extractor.model if extractor.model else ''}: "
          f"{correct} of {total} fields right ({accuracy:.1%}) on {len(cases)} invoices")  # fmt: skip
    if failures:
        worst = ", ".join(f"{f} {failures[f]}/{per_field[f]}" for f, _ in failures.most_common(5))
        print(f"most missed: {worst}")

    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    summary = {"extractor": args.extractor, "model": extractor.model, "accuracy": accuracy, "cases": results}
    (out / f"{args.extractor}.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", "utf-8")

    if accuracy < args.min_accuracy:
        print(f"FAIL: accuracy {accuracy:.1%} is below {args.min_accuracy:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

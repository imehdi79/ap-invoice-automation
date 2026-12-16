"""Score an extractor against the samples in evals/manifest.json, field by field.

    python evals/run.py                                  # offline rules baseline, free
    python evals/run.py --extractor claude               # needs ANTHROPIC_API_KEY; costs money
    python evals/run.py --extractor openai               # needs OPENAI_API_KEY; costs money
    python evals/run.py --extractor claude --model claude-sonnet-5-5 --min-accuracy 0.97 --report

Each case is scored on its header fields (number, dates, supplier, VAT ID, IBAN, PO, currency,
totals), the number of lines, and six fields per line. Cases an extractor cannot read by design
(photos and the Italian invoice for the rules baseline) are skipped and reported as skipped; they
do not count in the accuracy. Per case the run records latency, tokens, estimated cost and the
extractor's own notes, and prints totals, p50 and p95 latency, and accuracy per document kind and
language. Exits 1 when overall accuracy is below --min-accuracy, so CI can use it as a gate.
Results go to evals/results/<extractor>.json; --report also writes evals/results/<extractor>.md.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "invoices"
RESULTS = ROOT / "results"
sys.path.insert(0, str(ROOT.parent / "extractor"))

from app.base import sniff  # noqa: E402
from app.checks import normalize  # noqa: E402
from app.errors import ExtractionError, TransientError  # noqa: E402

HEADER = [
    "invoiceNumber", "invoiceDate", "dueDate", "supplierName", "supplierVatId", "supplierIban",
    "poNumber", "currency", "netTotal", "vatTotal", "grossTotal",
]  # fmt: skip
LINE = ["sku", "description", "quantity", "unitPrice", "vatRate", "netAmount"]
NUMERIC = {"netTotal", "vatTotal", "grossTotal", "quantity", "unitPrice", "vatRate", "netAmount"}
EXTRACTORS = ["rules", "claude", "openai"]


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


def load_manifest() -> list[dict]:
    """Every case: id, file, kind (invoice | receipt), language (de | it | en), rules (bool)."""
    return json.loads((ROOT / "manifest.json").read_text("utf-8"))


def can_read(extractor: str, case: dict) -> bool:
    """The rules baseline reads German and English text PDFs only; the models read every case."""
    return case["rules"] if extractor == "rules" else True


def make_extractor(kind: str, model: str | None):
    if kind == "rules":
        from app.rules import RulesExtractor

        return RulesExtractor()
    if kind == "openai":
        from app.main import DEFAULT_OPENAI_MODEL
        from app.openai_extractor import OpenAIExtractor

        return OpenAIExtractor(model=model or DEFAULT_OPENAI_MODEL)
    from app.claude import ClaudeExtractor
    from app.main import DEFAULT_MODEL

    return ClaudeExtractor(model=model or DEFAULT_MODEL)


def cost_usd(model: str | None, input_tokens: int | None, output_tokens: int | None) -> Decimal | None:
    """Estimated from the extractor's price table; None when unknown (or the table is missing)."""
    if model is None or input_tokens is None or output_tokens is None:
        return None
    try:
        from app.pricing import cost_usd as price
    except ImportError:
        return None
    return price(model, input_tokens, output_tokens)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile: the smallest value with at least p% of the values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


@dataclass
class CaseResult:
    case: dict
    rows: list[tuple[str, bool, object, object]] = field(default_factory=list)
    skipped: bool = False
    error: str | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost: Decimal | None = None
    notes: tuple[str, ...] = ()

    @property
    def right(self) -> int:
        return sum(ok for _, ok, _, _ in self.rows)

    def to_json(self) -> dict:
        misses = [{"field": f, "expected": e, "actual": a} for f, ok, e, a in self.rows if not ok]
        return {
            "case": self.case["id"],
            "kind": self.case["kind"],
            "language": self.case["language"],
            "skipped": self.skipped,
            "fields": len(self.rows),
            "correct": self.right,
            "error": self.error,
            "latencyMs": self.latency_ms,
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "costUsd": None if self.cost is None else format(self.cost, "f"),
            "notes": list(self.notes),
            "misses": misses,
        }


def run_case(extractor, case: dict) -> CaseResult:
    result = CaseResult(case)
    data = (SAMPLES / case["file"]).read_bytes()
    truth = json.loads((SAMPLES / f"{case['id']}.json").read_text("utf-8"))
    media_type = sniff(data)
    got = None
    start = time.perf_counter()
    try:
        if media_type is None:
            raise ExtractionError(f"{case['file']} is not a PDF, PNG, JPEG or WebP file")
        extraction = extractor.extract(data, media_type)
        result.latency_ms = round((time.perf_counter() - start) * 1000)
        result.input_tokens, result.output_tokens = extraction.input_tokens, extraction.output_tokens
        result.notes = tuple(extraction.notes)
        result.cost = cost_usd(extractor.model, extraction.input_tokens, extraction.output_tokens)
        got = normalize(extraction.invoice).model_dump(mode="json", by_alias=True)
    except (ExtractionError, TransientError) as err:
        result.latency_ms = round((time.perf_counter() - start) * 1000)
        result.error = str(err)
    result.rows = score(truth, got)
    return result


@dataclass
class Summary:
    extractor: str
    model: str | None
    results: list[CaseResult]

    @property
    def scored(self) -> list[CaseResult]:
        return [r for r in self.results if not r.skipped]

    @property
    def skipped(self) -> list[CaseResult]:
        return [r for r in self.results if r.skipped]

    @property
    def total(self) -> int:
        return sum(len(r.rows) for r in self.scored)

    @property
    def correct(self) -> int:
        return sum(r.right for r in self.scored)

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    def by(self, key: str) -> dict[str, tuple[int, int, int]]:
        """Group value -> (cases, fields right, fields) over the scored cases."""
        out: dict[str, tuple[int, int, int]] = {}
        for r in self.scored:
            cases, right, total = out.get(r.case[key], (0, 0, 0))
            out[r.case[key]] = (cases + 1, right + r.right, total + len(r.rows))
        return dict(sorted(out.items()))

    def misses(self) -> list[tuple[str, int, int]]:
        """(field, missed, scored) for every field missed at least once, most missed first."""
        seen, missed = Counter(), Counter()
        for r in self.scored:
            for f, ok, _, _ in r.rows:
                seen[f] += 1
                missed[f] += not ok
        return [(f, n, seen[f]) for f, n in missed.most_common() if n]

    @property
    def latencies(self) -> list[float]:
        return [r.latency_ms for r in self.scored if r.latency_ms is not None]

    @property
    def costs(self) -> list[Decimal]:
        return [r.cost for r in self.scored if r.cost is not None]

    @property
    def total_cost(self) -> Decimal | None:
        return sum(self.costs, Decimal("0")) if self.costs else None

    @property
    def average_cost(self) -> Decimal | None:
        return self.total_cost / len(self.costs) if self.costs else None

    def to_json(self) -> dict:
        tokens = lambda attr: sum(getattr(r, attr) or 0 for r in self.scored)  # noqa: E731
        groups = lambda key: {  # noqa: E731
            value: {"cases": cases, "correct": right, "fields": total}
            for value, (cases, right, total) in self.by(key).items()
        }
        return {
            "extractor": self.extractor,
            "model": self.model,
            "date": date.today().isoformat(),
            "accuracy": self.accuracy,
            "fields": self.total,
            "correct": self.correct,
            "casesRun": len(self.scored),
            "casesSkipped": [r.case["id"] for r in self.skipped],
            "byKind": groups("kind"),
            "byLanguage": groups("language"),
            "inputTokens": tokens("input_tokens"),
            "outputTokens": tokens("output_tokens"),
            "totalCostUsd": None if self.total_cost is None else format(self.total_cost, "f"),
            "averageCostUsd": None if self.average_cost is None else format(round(self.average_cost, 6), "f"),
            "latencyMsP50": percentile(self.latencies, 50),
            "latencyMsP95": percentile(self.latencies, 95),
            "cases": [r.to_json() for r in self.results],
        }


def usd(value: Decimal | None, model: str | None = "") -> str:
    if value is None:
        return "n/a (no model called)" if model is None else "unknown"
    return f"${value:.4f}"


def ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value:,.0f} ms"


def print_summary(s: Summary) -> None:
    name = s.extractor + (f" / {s.model}" if s.model else "")
    print(f"\n{name}: {s.correct} of {s.total} fields right ({s.accuracy:.1%}) on {len(s.scored)} cases, "
          f"{len(s.skipped)} skipped")  # fmt: skip
    for key in ("kind", "language"):
        parts = [f"{value} {right}/{total} ({right / total:.1%})" for value, (_, right, total) in s.by(key).items()]
        print(f"by {key}: {', '.join(parts) or 'nothing scored'}")
    misses = s.misses()
    if misses:
        print("most missed: " + ", ".join(f"{f} {n}/{seen}" for f, n, seen in misses[:5]))
    print(f"cost: {usd(s.total_cost, s.model)} total, {usd(s.average_cost, s.model)} per case")
    print(f"latency: p50 {ms(percentile(s.latencies, 50))}, p95 {ms(percentile(s.latencies, 95))}")


def report(s: Summary) -> str:
    """A short markdown report, ready to paste into a README."""
    skipped = ", ".join(r.case["id"] for r in s.skipped)
    lines = [
        f"# Eval report: {s.extractor}",
        "",
        "| | |",
        "| --- | --- |",
        f"| Model | {s.model or 'none (offline rules)'} |",
        f"| Date | {date.today().isoformat()} |",
        f"| Cases run | {len(s.scored)} |",
        f"| Cases skipped | {len(s.skipped)}{f' ({skipped})' if skipped else ''} |",
        f"| Accuracy | **{s.accuracy:.1%}** ({s.correct} of {s.total} fields) |",
        "",
        "## By document",
        "",
        "| Group | Cases | Fields right | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for key in ("kind", "language"):
        for value, (cases, right, total) in s.by(key).items():
            lines.append(f"| {key}: {value} | {cases} | {right} / {total} | {right / total:.1%} |")
    lines += ["", "## Most missed fields", ""]
    misses = s.misses()
    if misses:
        lines += ["| Field | Missed |", "| --- | ---: |"]
        lines += [f"| `{f}` | {n} of {seen} |" for f, n, seen in misses[:10]]
    else:
        lines.append("None: every scored field was right.")
    in_tokens = sum(r.input_tokens or 0 for r in s.scored)
    out_tokens = sum(r.output_tokens or 0 for r in s.scored)
    lines += [
        "",
        "## Cost and latency",
        "",
        "| | |",
        "| --- | --- |",
        f"| Tokens in / out | {in_tokens:,} / {out_tokens:,} |",
        f"| Cost, total | {usd(s.total_cost, s.model)} |",
        f"| Cost, per case | {usd(s.average_cost, s.model)} |",
        f"| Latency p50 | {ms(percentile(s.latencies, 50))} |",
        f"| Latency p95 | {ms(percentile(s.latencies, 95))} |",
        "",
        "Cost is estimated from the price table in `extractor/app/pricing.py`; latency is the wall-clock",
        "time of one extraction on the machine that ran the eval.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--extractor", choices=EXTRACTORS, default="rules")
    parser.add_argument("--model", help="model id (default: the service default for the extractor)")
    parser.add_argument("--min-accuracy", type=float, default=0.95)
    parser.add_argument("--only", help="run only cases whose id contains this text")
    parser.add_argument("--report", action="store_true", help="also write evals/results/<extractor>.md")
    args = parser.parse_args(argv)

    extractor = make_extractor(args.extractor, args.model)
    cases = [c for c in load_manifest() if not args.only or args.only in c["id"]]
    results = []

    print(f"{'case':32} {'fields':>6} {'right':>6} {'score':>7} {'latency':>9}")
    for case in cases:
        if not can_read(args.extractor, case):
            results.append(CaseResult(case, skipped=True))
            print(f"{case['id']:32} skipped: the {args.extractor} extractor does not read this case")
            continue
        r = run_case(extractor, case)
        results.append(r)
        flag = f"  ERROR: {r.error}" if r.error else ""
        print(f"{case['id']:32} {len(r.rows):6} {r.right:6} {r.right / len(r.rows):7.1%} {ms(r.latency_ms):>9}{flag}")
        for f, _, expected, actual in [row for row in r.rows if not row[1]][:4]:
            print(f"    {f}: expected {expected!r}, got {actual!r}")
        for note in r.notes:
            print(f"    note: {note}")

    summary = Summary(args.extractor, extractor.model, results)
    print_summary(summary)

    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{args.extractor}.json"
    out.write_text(json.dumps(summary.to_json(), indent=2, ensure_ascii=False) + "\n", "utf-8")
    if args.report:
        md = RESULTS / f"{args.extractor}.md"
        md.write_text(report(summary), "utf-8")
        print(f"report: {md.relative_to(ROOT.parent)}")

    if not summary.scored:
        print("FAIL: no case was scored")
        return 1
    if summary.accuracy < args.min_accuracy:
        print(f"FAIL: accuracy {summary.accuracy:.1%} is below {args.min_accuracy:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

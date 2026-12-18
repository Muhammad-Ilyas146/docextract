"""Measure extraction accuracy against ground truth, field by field and layout by layout.

    python -m eval.run_eval --extractor regex
    python -m eval.run_eval --extractor llm      # uses LLM_* settings from .env

A field counts as correct when it matches the ground truth exactly after normalisation.
"Correctly null" counts too: returning null for a field the invoice doesn't have is right,
and inventing a value for it is wrong. That's how we catch hallucinated due dates and taxes.
"""

import argparse
import asyncio
import json
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from app.config import get_settings
from app.schemas import InvoiceData
from app.services.extractors import ExtractionError, LLMExtractor, RegexExtractor
from app.services.pdf import extract_text

SCALAR_FIELDS = [
    "vendor_name", "invoice_number", "invoice_date", "due_date",
    "currency", "subtotal", "tax", "total",
]  # fmt: skip
NUMERIC = {"subtotal", "tax", "total"}


def _norm(field: str, value):
    if value is None:
        return None
    if field in NUMERIC:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    return str(value).strip().lower()


def score_line_items(pred: list[dict], truth: list[dict]) -> float:
    """Share of true line items found with the right quantity and amount (order-insensitive)."""
    if not truth:
        return 1.0 if not pred else 0.0
    remaining = [(_norm("total", p.get("quantity")), _norm("total", p.get("amount"))) for p in pred]
    hits = 0
    for t in truth:
        key = (_norm("total", t["quantity"]), _norm("total", t["amount"]))
        if key in remaining:
            remaining.remove(key)
            hits += 1
    return hits / len(truth)


def score(pred: InvoiceData | None, truth: dict) -> dict[str, float]:
    if pred is None:
        return {f: 0.0 for f in [*SCALAR_FIELDS, "line_items"]}
    p = pred.model_dump(mode="json")
    result = {f: float(_norm(f, p[f]) == _norm(f, truth[f])) for f in SCALAR_FIELDS}
    result["line_items"] = score_line_items(p["line_items"], truth["line_items"])
    return result


async def run(extractor_name: str, samples_dir: Path) -> dict:
    settings = get_settings()
    extractor = LLMExtractor(settings) if extractor_name == "llm" else RegexExtractor()
    truth_all = json.loads((samples_dir / "ground_truth.json").read_text())

    per_doc, failures, latencies = {}, 0, []
    for name, truth in truth_all.items():
        started = time.perf_counter()
        try:
            pred = await extractor.extract(extract_text(samples_dir / name))
        except ExtractionError:
            pred, failures = None, failures + 1
        latencies.append(time.perf_counter() - started)
        per_doc[name] = score(pred, truth)

    fields = [*SCALAR_FIELDS, "line_items"]
    by_field = {f: sum(d[f] for d in per_doc.values()) / len(per_doc) for f in fields}

    by_layout: dict[str, list[float]] = defaultdict(list)
    for name, d in per_doc.items():
        layout = name.rsplit("_", 1)[1].removesuffix(".pdf")
        by_layout[layout].append(sum(d.values()) / len(d))

    return {
        "extractor": extractor_name,
        "model": settings.llm_model if extractor_name == "llm" else None,
        "documents": len(per_doc),
        "failures": failures,
        "overall_accuracy": sum(by_field.values()) / len(by_field),
        "by_field": by_field,
        "by_layout": {k: sum(v) / len(v) for k, v in sorted(by_layout.items())},
        "avg_latency_s": sum(latencies) / len(latencies),
        "per_document": per_doc,
    }


def to_markdown(r: dict) -> str:
    label = r["extractor"] + (f" ({r['model']})" if r["model"] else "")
    lines = [
        f"### {label}: {r['overall_accuracy']:.0%} overall field accuracy",
        "",
        f"{r['documents']} documents, {r['failures']} failed, "
        f"avg {r['avg_latency_s'] * 1000:.0f} ms per document",
        "",
        "| Field | Accuracy |",
        "|---|---|",
        *[f"| {f} | {v:.0%} |" for f, v in r["by_field"].items()],
        "",
        "| Layout | Accuracy |",
        "|---|---|",
        *[f"| {k} | {v:.0%} |" for k, v in r["by_layout"].items()],
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--extractor", choices=["regex", "llm"], default="regex")
    parser.add_argument("--samples", default="eval/samples")
    parser.add_argument("--out", default="eval/results")
    args = parser.parse_args()

    result = asyncio.run(run(args.extractor, Path(args.samples)))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{args.extractor}.json").write_text(json.dumps(result, indent=2))
    (out / f"{args.extractor}.md").write_text(to_markdown(result))
    print(to_markdown(result))

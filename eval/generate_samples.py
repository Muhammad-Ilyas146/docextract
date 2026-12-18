"""Generate synthetic invoice PDFs plus a ground-truth file for evaluation and tests.

Three deliberately different layouts (US-style, Pakistani tax invoice, European minimal)
so that a naive rule-based extractor struggles and the LLM extractor has something to prove.

Usage:  python -m eval.generate_samples --out eval/samples --count 15
"""

import argparse
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

VENDORS = [
    "Northwind Supplies",
    "Indus Tech Solutions",
    "Ravi Textiles",
    "Blue Harbor Logistics",
    "Margalla Office Mart",
    "Kestrel Software",
    "Crescent Packaging",
    "Atlas Print House",
    "Sunrise Electricals",
    "Helios Cloud Services",
]
CLIENTS = ["Acme Retail", "Lahore Foods Co.", "Pioneer Builders", "Zeta Clinics"]
ITEMS = [
    ("A4 paper ream", 4, 15),
    ("Laser toner cartridge", 30, 120),
    ("Office chair", 80, 250),
    ("Network switch 24-port", 150, 400),
    ("Cloud hosting (monthly)", 50, 300),
    ("Consulting hours", 25, 90),
    ("Packaging boxes (100 pcs)", 20, 60),
    ("LED panel light", 10, 45),
    ("Annual software licence", 200, 900),
    ("Delivery charges", 5, 40),
]

TWO = Decimal("0.01")


def money(x: Decimal) -> Decimal:
    return x.quantize(TWO, rounding=ROUND_HALF_UP)


def fmt(x: Decimal) -> str:
    return f"{x:,.2f}"


@dataclass
class Invoice:
    template: str
    vendor: str
    client: str
    number: str
    issued: date
    due: date | None
    currency: str
    items: list[tuple[str, Decimal, Decimal, Decimal]]
    subtotal: Decimal | None
    tax_rate: Decimal | None
    tax: Decimal | None
    total: Decimal


def make_invoice(rng: random.Random, template: str) -> Invoice:
    issued = date(2026, 1, 1) + timedelta(days=rng.randint(0, 300))
    chosen = rng.sample(ITEMS, rng.randint(2, 5))
    scale = Decimal(280) if template == "pk" else Decimal(1)
    items = []
    for name, lo, hi in chosen:
        qty = Decimal(rng.randint(1, 12))
        price = money(Decimal(rng.randint(lo * 100, hi * 100)) / 100 * scale)
        items.append((name, qty, price, money(qty * price)))
    subtotal = money(sum((i[3] for i in items), Decimal(0)))

    if template == "us":
        rate = Decimal(rng.choice(["0.05", "0.08", "0.10"]))
        tax = money(subtotal * rate)
        return Invoice(
            template,
            rng.choice(VENDORS),
            rng.choice(CLIENTS),
            f"INV-{rng.randint(1000, 9999)}",
            issued,
            issued + timedelta(days=30),
            "USD",
            items,
            subtotal,
            rate,
            tax,
            subtotal + tax,
        )
    if template == "pk":
        rate = Decimal("0.17")
        tax = money(subtotal * rate)
        return Invoice(
            template,
            rng.choice(VENDORS) + " (Pvt) Ltd",
            rng.choice(CLIENTS),
            str(rng.randint(10000, 99999)),
            issued,
            issued + timedelta(days=14),
            "PKR",
            items,
            subtotal,
            rate,
            tax,
            subtotal + tax,
        )
    # "eu": no tax line, no subtotal, no due date
    return Invoice(
        template,
        rng.choice(VENDORS) + " GmbH",
        rng.choice(CLIENTS),
        f"A-{rng.randint(10, 99)}/{issued.year}",
        issued,
        None,
        "EUR",
        items,
        None,
        None,
        None,
        subtotal,
    )


def draw(inv: Invoice, path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    _, h = A4
    y = h - 60

    def line(text: str, x: float = 50, size: int = 10, bold: bool = False) -> None:
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(x, y, text)
        y -= size + 8

    if inv.template == "us":
        line(inv.vendor, size=18, bold=True)
        line("1200 Market Street, Suite 400")
        line("INVOICE", size=14, bold=True)
        line(f"Invoice #: {inv.number}")
        line(f"Date: {inv.issued.isoformat()}")
        line(f"Due Date: {inv.due.isoformat()}")
        line(f"Bill To: {inv.client}")
        line("Description    Qty    Unit Price    Amount", bold=True)
        for name, qty, price, amt in inv.items:
            line(f"{name}    {qty}    {fmt(price)}    {fmt(amt)}")
        line(f"Subtotal: {fmt(inv.subtotal)}")
        line(f"Tax ({int(inv.tax_rate * 100)}%): {fmt(inv.tax)}")
        line(f"Total (USD): {fmt(inv.total)}", bold=True)

    elif inv.template == "pk":
        line("TAX INVOICE", size=16, bold=True)
        line(f"Bill From: {inv.vendor}")
        line(f"Customer: {inv.client}")
        line(f"Invoice No. {inv.number}")
        line(f"Issued on {inv.issued.strftime('%d %B %Y')}")
        line(f"Payment due by {inv.due.strftime('%d %B %Y')}")
        line("Item / Qty / Rate / Value", bold=True)
        for name, qty, price, amt in inv.items:
            line(f"{name} / {qty} / PKR {fmt(price)} / PKR {fmt(amt)}")
        line(f"Sub Total PKR {fmt(inv.subtotal)}")
        line(f"GST 17% PKR {fmt(inv.tax)}")
        line(f"Amount Due PKR {fmt(inv.total)}", bold=True)

    else:  # eu
        line(f"Ref: {inv.number}", bold=True)
        line(f"Dated: {inv.issued.strftime('%d.%m.%Y')}")
        line(f"For: {inv.client}")
        for name, qty, price, amt in inv.items:
            line(f"{qty} x {name} @ EUR {fmt(price)} = EUR {fmt(amt)}")
        line(f"Grand Total: EUR {fmt(inv.total)}", bold=True)
        y = 60
        line(f"{inv.vendor} - Registered in Berlin - VAT exempt (small business)", size=8)

    c.showPage()
    c.save()


def ground_truth(inv: Invoice) -> dict:
    def s(x: Decimal | None) -> str | None:
        return None if x is None else str(x)

    return {
        "vendor_name": inv.vendor,
        "invoice_number": inv.number,
        "invoice_date": inv.issued.isoformat(),
        "due_date": inv.due.isoformat() if inv.due else None,
        "currency": inv.currency,
        "subtotal": s(inv.subtotal),
        "tax": s(inv.tax),
        "total": s(inv.total),
        "line_items": [
            {"description": n, "quantity": str(q), "unit_price": str(p), "amount": str(a)}
            for n, q, p, a in inv.items
        ],
    }


def generate(out_dir: Path, count: int = 15, seed: int = 7) -> dict[str, dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    templates = ["us", "pk", "eu"]
    truth: dict[str, dict] = {}
    for i in range(count):
        inv = make_invoice(rng, templates[i % 3])
        name = f"invoice_{i + 1:02d}_{inv.template}.pdf"
        draw(inv, out_dir / name)
        truth[name] = ground_truth(inv)
    (out_dir / "ground_truth.json").write_text(json.dumps(truth, indent=2))
    return truth


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="eval/samples")
    parser.add_argument("--count", type=int, default=15)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    generate(Path(args.out), args.count, args.seed)
    print(f"Wrote {args.count} invoices to {args.out}")

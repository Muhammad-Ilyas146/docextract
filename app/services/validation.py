"""Business-rule checks that run after extraction.

A model can return perfectly valid JSON that is still wrong (e.g. it misreads a total).
These checks catch arithmetic that does not add up, so a human can review the document
instead of the bad numbers flowing silently into an ERP.
"""

from decimal import Decimal

from app.schemas import InvoiceData

TOLERANCE = Decimal("0.05")


def check_invoice(data: InvoiceData) -> list[str]:
    warnings: list[str] = []

    if data.total is None:
        warnings.append("Missing total amount.")
    if data.invoice_number is None:
        warnings.append("Missing invoice number.")

    amounts = [item.amount for item in data.line_items]
    if amounts and all(a is not None for a in amounts) and data.subtotal is not None:
        items_sum = sum(amounts, Decimal("0"))
        if abs(items_sum - data.subtotal) > TOLERANCE:
            warnings.append(f"Line items add up to {items_sum}, but subtotal is {data.subtotal}.")

    for i, item in enumerate(data.line_items, start=1):
        if None not in (item.quantity, item.unit_price, item.amount):
            expected = item.quantity * item.unit_price
            if abs(expected - item.amount) > TOLERANCE:
                warnings.append(
                    f"Line {i}: {item.quantity} x {item.unit_price} = {expected}, "
                    f"but amount is {item.amount}."
                )

    if None not in (data.subtotal, data.total):
        expected_total = data.subtotal + (data.tax or Decimal("0"))
        if abs(expected_total - data.total) > TOLERANCE:
            warnings.append(
                f"Subtotal {data.subtotal} + tax {data.tax or 0} = {expected_total}, "
                f"but total is {data.total}."
            )

    if data.invoice_date and data.due_date and data.due_date < data.invoice_date:
        warnings.append("Due date is before invoice date.")

    return warnings

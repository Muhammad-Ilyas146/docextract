import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.schemas import InvoiceData, LineItem
from app.services.extractors import ExtractionError, LLMExtractor, RegexExtractor
from app.services.pdf import extract_text
from app.services.validation import check_invoice
from tests.conftest import SAMPLES_DIR

# ---------------- LLM extractor (with a fake client, no network) ----------------


class FakeLLM:
    """Mimics openai.AsyncOpenAI: returns scripted replies and records what it was sent."""

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(list(kwargs["messages"]))
        content = self.replies.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


VALID = json.dumps(
    {
        "vendor_name": "Kestrel Software",
        "invoice_number": "INV-1",
        "invoice_date": "2026-03-01",
        "due_date": None,
        "currency": "USD",
        "subtotal": 100,
        "tax": 10,
        "total": 110,
        "line_items": [{"description": "Licence", "quantity": 1, "unit_price": 100, "amount": 100}],
    }
)


def make_extractor(replies, retries=2):
    fake = FakeLLM(replies)
    return LLMExtractor(Settings(llm_max_retries=retries), client=fake), fake


async def test_llm_valid_first_try():
    extractor, fake = make_extractor([VALID])
    data = await extractor.extract("some invoice text")
    assert data.total == Decimal("110")
    assert data.due_date is None
    assert len(fake.calls) == 1


async def test_llm_handles_code_fences():
    extractor, _ = make_extractor([f"```json\n{VALID}\n```"])
    assert (await extractor.extract("text")).invoice_number == "INV-1"


async def test_llm_retries_with_validation_error():
    bad = json.dumps({"total": "about a hundred"})
    extractor, fake = make_extractor([bad, VALID])
    data = await extractor.extract("text")

    assert data.vendor_name == "Kestrel Software"
    assert len(fake.calls) == 2
    # The retry message shows the model what went wrong.
    assert "did not match the schema" in fake.calls[1][-1]["content"]


async def test_llm_gives_up_after_max_retries():
    extractor, fake = make_extractor(["not json"] * 3, retries=2)
    with pytest.raises(ExtractionError):
        await extractor.extract("text")
    assert len(fake.calls) == 3


# ---------------- Regex baseline on generated samples ----------------


async def test_regex_baseline_on_us_layout(samples):
    name = next(n for n in samples if n.endswith("_us.pdf"))
    data = await RegexExtractor().extract(extract_text(SAMPLES_DIR / name))
    truth = samples[name]
    assert data.invoice_number == truth["invoice_number"]
    assert str(data.subtotal) == truth["subtotal"]
    assert str(data.total) == truth["total"]
    assert data.currency == "USD"


# ---------------- Business-rule checks ----------------


def test_clean_invoice_has_no_warnings():
    data = InvoiceData(
        invoice_number="1",
        subtotal=Decimal("100"),
        tax=Decimal("10"),
        total=Decimal("110"),
        line_items=[
            LineItem(
                description="x",
                quantity=Decimal("2"),
                unit_price=Decimal("50"),
                amount=Decimal("100"),
            )
        ],
    )
    assert check_invoice(data) == []


def test_flags_arithmetic_that_does_not_add_up():
    data = InvoiceData(
        invoice_number="1",
        subtotal=Decimal("100"),
        tax=Decimal("10"),
        total=Decimal("150"),
        line_items=[
            LineItem(
                description="x",
                quantity=Decimal("2"),
                unit_price=Decimal("50"),
                amount=Decimal("90"),
            )
        ],
    )
    warnings = check_invoice(data)
    assert any("Line items add up to 90" in w for w in warnings)
    assert any("Line 1" in w for w in warnings)
    assert any("but total is 150" in w for w in warnings)


def test_flags_missing_fields():
    warnings = check_invoice(InvoiceData())
    assert "Missing total amount." in warnings
    assert "Missing invoice number." in warnings

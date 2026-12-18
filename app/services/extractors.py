"""Two interchangeable extractors behind one interface.

- RegexExtractor: hand-written rules. Fast, free, offline, and brittle: it only knows the
  layouts it was written for. Kept as a baseline so the evaluation can show what the LLM adds.
- LLMExtractor: sends the PDF text to any OpenAI-compatible chat endpoint (OpenAI, Groq,
  Gemini's OpenAI endpoint, a local Ollama model...), asks for JSON matching InvoiceData,
  validates it with Pydantic, and retries with the validation error if the model gets it wrong.
"""

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol

from pydantic import ValidationError

from app.config import Settings
from app.schemas import InvoiceData, LineItem


class ExtractionError(Exception):
    pass


class Extractor(Protocol):
    name: str

    async def extract(self, text: str) -> InvoiceData: ...


# --------------------------------------------------------------------------------------
# Rule-based baseline
# --------------------------------------------------------------------------------------

_AMOUNT = r"([\d,]+\.\d{2})"
_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%m/%d/%Y")


def _to_decimal(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def _to_date(raw: str | None) -> date | None:
    if raw is None:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _search(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip() if m else None


class RegexExtractor:
    name = "regex"

    async def extract(self, text: str) -> InvoiceData:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

        vendor = _search(r"^Bill From:\s*(.+)$", text) or (lines[0] if lines else None)
        number = _search(r"Invoice\s*(?:#|No\.?|Number)\s*:?\s*([A-Z0-9][\w\-/]*)", text)
        invoice_date = _to_date(
            _search(r"^(?:Invoice\s+)?Date\s*:\s*(.+)$", text)
            or _search(r"Issued on\s+(.+)$", text)
        )
        due_date = _to_date(
            _search(r"Due Date\s*:\s*(.+)$", text) or _search(r"due by\s+(.+)$", text)
        )

        currency = None
        for code in ("USD", "PKR", "EUR", "GBP", "AED", "SAR"):
            if re.search(rf"\b{code}\b", text):
                currency = code
                break
        if currency is None and "$" in text:
            currency = "USD"

        subtotal = _to_decimal(_search(rf"Sub\s*-?\s*total\D*{_AMOUNT}", text))
        tax = _to_decimal(_search(rf"^(?:Tax|VAT|GST)\b.*?{_AMOUNT}\s*$", text))
        total = _to_decimal(
            _search(rf"^(?:Grand\s+)?Total\b.*?{_AMOUNT}\s*$", text)
            or _search(rf"^Amount Due\D*{_AMOUNT}", text)
        )

        items: list[LineItem] = []
        row = re.compile(rf"^(.+?)\s{{2,}}(\d+(?:\.\d+)?)\s+{_AMOUNT}\s+{_AMOUNT}$")
        for ln in lines:
            m = row.match(ln)
            if m:
                items.append(
                    LineItem(
                        description=m.group(1).strip(),
                        quantity=_to_decimal(m.group(2)),
                        unit_price=_to_decimal(m.group(3)),
                        amount=_to_decimal(m.group(4)),
                    )
                )

        return InvoiceData(
            vendor_name=vendor,
            invoice_number=number,
            invoice_date=invoice_date,
            due_date=due_date,
            currency=currency,
            subtotal=subtotal,
            tax=tax,
            total=total,
            line_items=items,
        )


# --------------------------------------------------------------------------------------
# LLM extractor
# --------------------------------------------------------------------------------------

SYSTEM_PROMPT = """You extract data from invoices. Reply with ONE JSON object only, no prose.

Rules:
- Follow this JSON schema exactly: {schema}
- If a field is not present in the document, set it to null. Never guess or calculate a
  value that is not written on the invoice.
- vendor_name is the company that ISSUED the invoice, not the customer.
- Dates as YYYY-MM-DD. Amounts as plain numbers without currency symbols or thousands
  separators. currency as a 3-letter ISO 4217 code.
"""

MAX_INPUT_CHARS = 20_000


def _strip_code_fence(content: str) -> str:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
    return content


class LLMExtractor:
    name = "llm"

    def __init__(self, settings: Settings, client=None):
        self.model = settings.llm_model
        self.max_retries = settings.llm_max_retries
        if client is None:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key or "not-needed-for-local-models",
                timeout=settings.llm_timeout_seconds,
            )
        self.client = client
        self.system_prompt = SYSTEM_PROMPT.format(
            schema=json.dumps(InvoiceData.model_json_schema())
        )

    async def extract(self, text: str) -> InvoiceData:
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": f"Invoice text:\n\n{text[:MAX_INPUT_CHARS]}"},
        ]
        last_error = ""
        for _attempt in range(self.max_retries + 1):
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0,
                response_format={"type": "json_object"},
            )
            content = _strip_code_fence(response.choices[0].message.content or "")
            try:
                return InvoiceData.model_validate_json(content)
            except ValidationError as exc:
                last_error = str(exc)
                # Show the model its own answer and exactly what was wrong, then retry.
                messages += [
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": (
                            "That JSON did not match the schema. Errors:\n"
                            f"{last_error}\nReturn the corrected JSON object only."
                        ),
                    },
                ]
        raise ExtractionError(
            f"Model output failed validation after {self.max_retries + 1} attempts: {last_error}"
        )


def get_extractor(settings: Settings) -> Extractor:
    if settings.extractor == "llm":
        return LLMExtractor(settings)
    return RegexExtractor()

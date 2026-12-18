# DocExtract API

[![CI](https://github.com/Muhammad-Ilyas146/docextract/actions/workflows/ci.yml/badge.svg)](https://github.com/Muhammad-Ilyas146/docextract/actions/workflows/ci.yml)

**Upload an invoice PDF, get back validated, structured JSON, ready for an ERP or accounting system.**

A FastAPI service that extracts vendor, dates, totals and line items from invoices using an LLM
(any OpenAI-compatible model, including free local ones), validates the output against a strict
schema, and flags invoices whose numbers don't add up so a person reviews them before they
reach the books.

<!-- TODO: add a 20-second demo GIF here: upload in Swagger UI -> JSON result -->

---

## Why this exists

Finance teams still re-type invoices by hand. Rule-based parsers break as soon as a new vendor
sends a different layout. LLMs handle any layout but can return malformed JSON or misread a
number. This service combines both safety nets:

1. **Schema validation**: the model's output must parse into a strict Pydantic model. If it
   doesn't, the model is shown its error and retries.
2. **Business-rule checks**: line items must sum to the subtotal, subtotal + tax must equal the
   total, the due date can't be before the invoice date. Anything off is returned as a warning
   instead of being trusted silently.
3. **Strict nulls**: a field that isn't on the invoice is `null`, never guessed. The evaluation
   penalises invented values.

## Architecture

```mermaid
flowchart LR
    C[Client] -->|POST /documents PDF| API[FastAPI]
    API -->|save file, status=pending| DB[(PostgreSQL)]
    API -->|202 Accepted + id| C
    API -.->|background task| P[Pipeline]
    P --> T[PDF to text<br/>pypdf]
    T --> E{Extractor}
    E -->|EXTRACTOR=llm| L[LLM<br/>OpenAI / Groq / Ollama]
    E -->|EXTRACTOR=regex| R[Rule-based baseline]
    L --> V[Pydantic validation<br/>+ retry on error]
    R --> V
    V --> B[Business-rule checks]
    B -->|status=done, data, warnings| DB
    C -->|GET /documents/id| API
```

## Features

- **JWT authentication**: register, log in, every document is private to its owner (other
  users get `404`, so ids can't be probed)
- **Async upload pipeline**: upload returns `202` immediately; extraction runs in the background
  and the status moves `pending → processing → done / failed`
- **Provider-agnostic LLM extraction**: OpenAI, Groq, Gemini, OpenRouter or a local Ollama
  model, switched with environment variables, no code changes
- **Safe uploads**: streamed to disk in chunks, size-limited, and checked by file signature
  (`%PDF-`), not by the client's claimed content type
- **Evaluation harness**: field-level accuracy against ground truth, per field and per layout
- **Production basics**: Alembic migrations, Docker + Compose with Postgres, health check,
  non-root container, GitHub Actions CI (lint, tests, coverage gate, migrations on real Postgres,
  Docker build)

## Quick start

### With Docker (Postgres included)

```bash
cp .env.example .env          # set JWT_SECRET; optionally an LLM provider
docker compose up --build
```

Open **http://localhost:8000/docs** for interactive Swagger docs.

### Locally (SQLite)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload
```

## Using the API

```bash
# 1. Register and get a token
curl -X POST localhost:8000/auth/register -H "Content-Type: application/json" \
     -d '{"email": "me@example.com", "password": "a-long-password"}'
TOKEN=$(curl -s -X POST localhost:8000/auth/token \
     -d "username=me@example.com&password=a-long-password" | jq -r .access_token)

# 2. Upload an invoice
curl -X POST localhost:8000/documents -H "Authorization: Bearer $TOKEN" \
     -F "file=@eval/samples/invoice_01_us.pdf"

# 3. Fetch the result
curl localhost:8000/documents/<id> -H "Authorization: Bearer $TOKEN"
```

Response (abbreviated):

```json
{
  "status": "done",
  "extractor": "regex",
  "data": {
    "vendor_name": "Indus Tech Solutions",
    "invoice_number": "INV-7851",
    "invoice_date": "2026-06-15",
    "due_date": "2026-07-15",
    "currency": "USD",
    "subtotal": "832.26",
    "tax": "41.61",
    "total": "873.87",
    "line_items": [
      {"description": "Packaging boxes (100 pcs)", "quantity": "9", "unit_price": "23.85", "amount": "214.65"},
      {"description": "A4 paper ream", "quantity": "6", "unit_price": "5.18", "amount": "31.08"},
      {"description": "Laser toner cartridge", "quantity": "9", "unit_price": "65.17", "amount": "586.53"}
    ]
  },
  "warnings": []
}
```

| Endpoint | Description |
|---|---|
| `POST /auth/register` | Create an account |
| `POST /auth/token` | Log in (OAuth2 password flow) and get a JWT |
| `GET /auth/me` | Current user |
| `POST /documents` | Upload a PDF; extraction starts in the background |
| `GET /documents?status=done&limit=20&offset=0` | List your documents |
| `GET /documents/{id}` | Status, extracted data and warnings |
| `POST /documents/{id}/reprocess` | Run extraction again (e.g. after switching models) |
| `DELETE /documents/{id}` | Delete the document and its file |
| `GET /health` | Liveness + database check |

## Choosing a model

Set these in `.env`:

| Provider | `LLM_BASE_URL` | `LLM_MODEL` (example) |
|---|---|---|
| OpenAI | *(leave empty)* | `gpt-4o-mini` |
| Groq | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` |
| Ollama (local, free) | `http://localhost:11434/v1` | `qwen2.5:3b` |

and `EXTRACTOR=llm`. With `EXTRACTOR=regex` the service runs fully offline.

## Evaluation

```bash
python -m eval.generate_samples            # 15 synthetic invoices in 3 different layouts
python -m eval.run_eval --extractor regex
python -m eval.run_eval --extractor llm    # uses your LLM_* settings
```

Every field is compared with ground truth. Returning `null` for a field the invoice doesn't
have counts as correct; inventing a value counts as wrong.

| Extractor | Overall | US layout | PK tax invoice | EU minimal | Avg latency |
|---|---|---|---|---|---|
| Rule-based baseline | 81% | 100% | 89% | 56% | 3 ms |
| LLM (`<model>`) | *run it* | | | | |

The baseline is perfect on the layout its rules were written for and falls apart on one it
has never seen. It misses the vendor (printed in the footer), the reference number and the
European date format, and finds no line items. That gap is what the LLM extractor is for.

## Tests

```bash
pytest --cov
```

21 tests, ~94% coverage. They cover auth, ownership isolation, upload limits and file-type
checks, pagination, PDFs with no text layer, the LLM retry loop (with a fake client, so no
API key or network is needed in CI), and the business-rule checks.

## Project structure

```
app/
  main.py              FastAPI app, health check
  config.py            settings from environment variables
  models.py            SQLAlchemy models (User, Document)
  schemas.py           Pydantic schemas, including the InvoiceData extraction schema
  security.py          password hashing, JWT
  routers/             auth and documents endpoints
  services/
    pdf.py             PDF -> text
    extractors.py      LLM extractor + rule-based baseline
    validation.py      business-rule checks
    pipeline.py        background processing
alembic/               database migrations
eval/                  sample generator + accuracy evaluation
tests/
```

## Roadmap

- OCR for scanned PDFs (Tesseract or a vision model)
- Task queue (Celery / ARQ) for horizontal scaling instead of in-process background tasks
- Webhook callback when processing finishes
- Rate limiting per user
- Export to CSV / push to an accounting system's API

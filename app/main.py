import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.routers import auth, documents

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.jwt_secret == "change-me-in-production":
        logging.getLogger(__name__).warning("JWT_SECRET is the default value. Set it in .env!")
    yield


app = FastAPI(
    title="DocExtract API",
    description=(
        "Upload invoice PDFs and get back validated, structured JSON. "
        "Extraction runs in the background with an LLM (any OpenAI-compatible model) "
        "or an offline rule-based baseline, then business-rule checks flag totals "
        "that don't add up."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(documents.router)


@app.get("/health", tags=["health"])
async def health() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok", "extractor": get_settings().extractor}

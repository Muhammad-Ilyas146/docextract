import logging
import time

from app.config import get_settings
from app.db import SessionLocal
from app.models import Document, DocumentStatus
from app.services.extractors import ExtractionError, Extractor, get_extractor
from app.services.pdf import PdfTextError, extract_text
from app.services.validation import check_invoice

logger = logging.getLogger(__name__)


async def process_document(document_id: str, extractor: Extractor | None = None) -> None:
    """Run in the background after upload: PDF -> text -> structured data -> checks."""
    extractor = extractor or get_extractor(get_settings())

    async with SessionLocal() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            logger.warning("Document %s disappeared before processing", document_id)
            return
        doc.status = DocumentStatus.PROCESSING
        doc.extractor = extractor.name
        await session.commit()

        started = time.perf_counter()
        try:
            text = extract_text(doc.stored_path)
            data = await extractor.extract(text)
            doc.data = data.model_dump(mode="json")
            doc.warnings = check_invoice(data)
            doc.status = DocumentStatus.DONE
            doc.error = None
        except (PdfTextError, ExtractionError) as exc:
            doc.status = DocumentStatus.FAILED
            doc.error = str(exc)
        except Exception:  # never leave a document stuck in "processing"
            logger.exception("Unexpected error processing %s", document_id)
            doc.status = DocumentStatus.FAILED
            doc.error = "Internal error during extraction."
        finally:
            doc.processing_ms = int((time.perf_counter() - started) * 1000)
            await session.commit()

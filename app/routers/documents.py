import uuid
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.deps import get_current_user
from app.models import Document, DocumentStatus, User
from app.schemas import DocumentList, DocumentOut
from app.services.pipeline import process_document

router = APIRouter(prefix="/documents", tags=["documents"])

CHUNK = 1024 * 1024


async def _get_owned(document_id: str, user: User, session: AsyncSession) -> Document:
    doc = await session.get(Document, document_id)
    # 404 (not 403) for other users' documents, so ids can't be probed.
    if doc is None or doc.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc


@router.post("", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    file: UploadFile,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Document:
    settings = get_settings()
    max_bytes = settings.max_upload_mb * 1024 * 1024

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_path = upload_dir / f"{uuid.uuid4()}.pdf"

    # Stream to disk in chunks so a large upload never sits fully in memory.
    size = 0
    first_bytes = b""
    with stored_path.open("wb") as out:
        while chunk := await file.read(CHUNK):
            if not first_bytes:
                first_bytes = chunk[:5]
            size += len(chunk)
            if size > max_bytes:
                out.close()
                stored_path.unlink(missing_ok=True)
                raise HTTPException(
                    413,  # Content Too Large (constant name differs across Starlette versions)
                    f"File is larger than {settings.max_upload_mb} MB",
                )
            out.write(chunk)

    # Check the file's magic bytes, not just the client-supplied content type.
    if first_bytes != b"%PDF-":
        stored_path.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PDF files are supported")

    doc = Document(
        owner_id=user.id,
        filename=(file.filename or "upload.pdf")[:255],
        stored_path=str(stored_path),
        status=DocumentStatus.PENDING,
        warnings=[],
    )
    session.add(doc)
    await session.commit()
    await session.refresh(doc)

    background.add_task(process_document, doc.id)
    return doc


@router.get("", response_model=DocumentList)
async def list_documents(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status_filter: DocumentStatus | None = Query(None, alias="status"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> DocumentList:
    query = select(Document).where(Document.owner_id == user.id)
    if status_filter:
        query = query.where(Document.status == status_filter)

    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.scalars(
        query.order_by(Document.created_at.desc()).limit(limit).offset(offset)
    )
    return DocumentList(
        items=[DocumentOut.model_validate(d) for d in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Document:
    return await _get_owned(document_id, user, session)


@router.post(
    "/{document_id}/reprocess", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED
)
async def reprocess_document(
    document_id: str,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Document:
    doc = await _get_owned(document_id, user, session)
    if doc.status == DocumentStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document is already being processed")
    doc.status = DocumentStatus.PENDING
    await session.commit()
    await session.refresh(doc)
    background.add_task(process_document, doc.id)
    return doc


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    doc = await _get_owned(document_id, user, session)
    Path(doc.stored_path).unlink(missing_ok=True)
    await session.delete(doc)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

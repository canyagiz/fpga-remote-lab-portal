"""The bitstream archive and the copy report built on top of it."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import Lab, UploadedBitstream, User
from app.schemas import (
    BitstreamOut,
    BitstreamPage,
    CopyClusterOut,
    CopyUploadOut,
    PlagiarismReportOut,
)
from app.services import bitstreams as bitstream_service

router = APIRouter(prefix="/admin", tags=["admin-bitstreams"], dependencies=[Depends(require_admin)])


def to_out(record: UploadedBitstream, username: str, lab_name: str) -> BitstreamOut:
    return BitstreamOut(
        id=record.id,
        reservation_id=record.reservation_id,
        user_id=record.user_id,
        username=username,
        lab_id=record.lab_id,
        lab_name=lab_name,
        filename=record.filename,
        sha256=record.sha256,
        size_bytes=record.size_bytes,
        programmed_ok=record.programmed_ok,
        uploaded_at=record.uploaded_at,
        has_file=bitstream_service.resolve_stored_file(record) is not None,
    )


def build_bitstream_page(
    db: Session,
    *,
    visible_user_ids: set[int] | None,
    lab_id: int | None,
    user_id: int | None,
    sha256: str | None,
    limit: int,
    offset: int,
) -> BitstreamPage:
    query = (
        select(UploadedBitstream, User.username, Lab.name)
        .join(User, User.id == UploadedBitstream.user_id)
        .join(Lab, Lab.id == UploadedBitstream.lab_id)
    )
    if visible_user_ids is not None:
        if not visible_user_ids:
            return BitstreamPage(total=0, limit=limit, offset=offset, rows=[])
        query = query.where(UploadedBitstream.user_id.in_(visible_user_ids))
    if lab_id is not None:
        query = query.where(UploadedBitstream.lab_id == lab_id)
    if user_id is not None:
        query = query.where(UploadedBitstream.user_id == user_id)
    if sha256:
        # Prefix match, so pasting the short hash shown in the table finds
        # the other copies of the same file.
        query = query.where(UploadedBitstream.sha256.startswith(sha256.strip().lower()))

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(UploadedBitstream.uploaded_at.desc()).limit(limit).offset(offset)
    ).all()
    return BitstreamPage(
        total=total,
        limit=limit,
        offset=offset,
        rows=[to_out(record, username, lab_name) for record, username, lab_name in rows],
    )


def build_plagiarism_report(
    db: Session, *, visible_user_ids: set[int] | None, lab_id: int | None
) -> PlagiarismReportOut:
    clusters = bitstream_service.copy_clusters(db, lab_id=lab_id, user_ids=visible_user_ids)
    nodes, edges = bitstream_service.copy_graph(clusters)
    return PlagiarismReportOut(
        clusters=[
            CopyClusterOut(
                sha256=cluster.sha256,
                filename=cluster.filename,
                size_bytes=cluster.size_bytes,
                lab_id=cluster.lab_id,
                lab_name=cluster.lab_name,
                uploads=[
                    CopyUploadOut(user_id=user_id, username=username, uploaded_at=uploaded_at)
                    for user_id, username, uploaded_at in cluster.uploads
                ],
            )
            for cluster in clusters
        ],
        nodes=nodes,
        edges=edges,
    )


@router.get("/bitstreams", response_model=BitstreamPage)
def list_bitstreams(
    lab_id: int | None = None,
    user_id: int | None = None,
    sha256: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return build_bitstream_page(
        db,
        visible_user_ids=None,
        lab_id=lab_id,
        user_id=user_id,
        sha256=sha256,
        limit=limit,
        offset=offset,
    )


@router.get("/bitstreams/{bitstream_id}/download")
def download_bitstream(bitstream_id: int, db: Session = Depends(get_db)):
    record = db.get(UploadedBitstream, bitstream_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bitstream not found")

    path = bitstream_service.resolve_stored_file(record)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="The archived file is no longer available - only its record remains",
        )

    # application/octet-stream, never a guessed type: this is an opaque
    # binary the browser must download rather than try to render.
    return FileResponse(path, media_type="application/octet-stream", filename=record.filename)


@router.get("/plagiarism", response_model=PlagiarismReportOut)
def plagiarism_report(lab_id: int | None = None, db: Session = Depends(get_db)):
    """Byte-identical submissions from more than one person.

    This reports file identity and nothing more. Two students who wrote
    the same design independently produce different bitstreams (Quartus
    output is not reproducible byte-for-byte between runs), so a match
    here means the same *file* changed hands - but whether that was
    collaboration, a shared starting point, or copying is a judgement for
    a human, and the report is deliberately worded as "identical
    uploads", not as an accusation.
    """
    return build_plagiarism_report(db, visible_user_ids=None, lab_id=lab_id)

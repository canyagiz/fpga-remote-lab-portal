"""Archiving uploaded bitstreams, and finding identical ones.

A bitstream is the compiled output that configures the FPGA - the file a
student uploads in lab mode. It is written to the board's volatile
configuration RAM, so it survives neither a power cycle nor the next
user's upload: without archiving it here, "what was actually running in
that session" becomes unanswerable the moment the session ends.

The copy report is the second reason to keep them. Two students handing
in byte-identical files is not proof of anything on its own - but it is
the one signal the system can produce automatically, and it is exactly
what the old WebLab instructor panel produced.
"""

import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Lab, Reservation, UploadedBitstream, User, UserRole

logger = logging.getLogger("fpga_remote_lab")

# sha256 of zero bytes. A truncated or failed upload hashes to this, and
# every one of them would otherwise "match" every other, producing a
# cluster that means nothing.
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()

# Only these characters survive into a stored filename. The name comes
# straight from a browser's multipart body, so it is attacker-controlled:
# without this, "../../etc/cron.d/x" would be a path traversal and the
# archive directory would be a write primitive.
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]")


def archive_root() -> Path:
    return Path(settings.bitstream_archive_dir).expanduser().resolve()


def _safe_filename(name: str) -> str:
    cleaned = _SAFE_FILENAME.sub("_", (name or "").strip()) or "upload.bin"
    # Leading dots would make the file hidden, and "." / ".." are the
    # traversal cases the substitution above cannot express away.
    cleaned = cleaned.lstrip(".") or "upload.bin"
    return cleaned[:120]


def store(
    db: Session,
    *,
    reservation: Reservation,
    user: User,
    lab: Lab,
    filename: str,
    content: bytes,
    programmed_ok: bool | None = None,
) -> UploadedBitstream:
    """Hash, write to the archive, and record one upload.

    Never raises on a storage failure: the upload itself is the user's
    real work and must not be broken by a full disk on the archive
    volume. A row is still written with stored_path=None, which keeps the
    hash (and therefore the audit trail and the copy report) intact.
    """
    sha256 = hashlib.sha256(content).hexdigest()
    stored_path: str | None = None

    try:
        directory = archive_root() / str(reservation.id)
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
        target = directory / f"{stamp}_{_safe_filename(filename)}"
        target.write_bytes(content)
        stored_path = str(target)
    except OSError:
        logger.exception("Could not archive bitstream for reservation %d", reservation.id)

    record = UploadedBitstream(
        reservation_id=reservation.id,
        user_id=user.id,
        lab_id=lab.id,
        filename=_safe_filename(filename),
        sha256=sha256,
        size_bytes=len(content),
        stored_path=stored_path,
        programmed_ok=programmed_ok,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def resolve_stored_file(record: UploadedBitstream) -> Path | None:
    """The archived file, if it is still there and still inside the archive.

    The containment check is not paranoia about our own writes - it stops
    a hand-edited or restored-from-backup stored_path from turning the
    admin download endpoint into "read any file on the server".
    """
    if not record.stored_path:
        return None
    path = Path(record.stored_path)
    try:
        resolved = path.resolve()
        resolved.relative_to(archive_root())
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_file() else None


def delete_files_for_reservations(db: Session, reservation_ids: list[int]) -> int:
    """Unlink archived files for the given reservations.

    The rows go away on their own (ON DELETE CASCADE), but Postgres has no
    way to remove the files those rows point at, so anything deleting
    reservations calls this first.
    """
    if not reservation_ids:
        return 0
    removed = 0
    records = db.scalars(
        select(UploadedBitstream).where(UploadedBitstream.reservation_id.in_(reservation_ids))
    ).all()
    for record in records:
        path = resolve_stored_file(record)
        if path is None:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            logger.warning("Could not delete archived bitstream %s", path)
    return removed


@dataclass
class CopyCluster:
    """One set of byte-identical uploads made by more than one person."""

    sha256: str
    filename: str
    size_bytes: int
    lab_id: int
    lab_name: str
    # (user_id, username, uploaded_at), earliest first. The first entry is
    # treated as the origin and everyone after it as having submitted the
    # same bytes later - which is an ordering, not an accusation.
    uploads: list[tuple[int, str, datetime]] = field(default_factory=list)


def copy_clusters(
    db: Session,
    *,
    lab_id: int | None = None,
    user_ids: set[int] | None = None,
) -> list[CopyCluster]:
    """Find hashes submitted by more than one distinct user.

    Two exclusions, both inherited from the old system because both
    produce nothing but false positives otherwise:

      * empty uploads, which all share one hash;
      * any hash whose earliest uploader was an admin or instructor -
        that is a starter file or worked example handed to the class, so
        every student legitimately has a copy of it.
    """
    query = select(UploadedBitstream, User.username, Lab.name).join(
        User, User.id == UploadedBitstream.user_id
    ).join(Lab, Lab.id == UploadedBitstream.lab_id).where(
        UploadedBitstream.sha256 != _EMPTY_SHA256
    ).order_by(UploadedBitstream.uploaded_at)

    if lab_id is not None:
        query = query.where(UploadedBitstream.lab_id == lab_id)
    if user_ids is not None:
        if not user_ids:
            return []
        query = query.where(UploadedBitstream.user_id.in_(user_ids))

    rows = db.execute(query).all()

    staff_ids = set(
        db.scalars(
            select(User.id).where(User.role.in_([UserRole.admin, UserRole.instructor]))
        ).all()
    )

    by_hash: dict[str, CopyCluster] = {}
    seen_user_per_hash: dict[str, set[int]] = {}
    for record, username, lab_name in rows:
        cluster = by_hash.get(record.sha256)
        if cluster is None:
            cluster = CopyCluster(
                sha256=record.sha256,
                filename=record.filename,
                size_bytes=record.size_bytes,
                lab_id=record.lab_id,
                lab_name=lab_name,
            )
            by_hash[record.sha256] = cluster
            seen_user_per_hash[record.sha256] = set()
        # One entry per person per hash: re-uploading your own file twice
        # is not a second copy of it.
        if record.user_id in seen_user_per_hash[record.sha256]:
            continue
        seen_user_per_hash[record.sha256].add(record.user_id)
        cluster.uploads.append((record.user_id, username, record.uploaded_at))

    result = []
    for cluster in by_hash.values():
        if len(cluster.uploads) < 2:
            continue
        first_user_id = cluster.uploads[0][0]
        if first_user_id in staff_ids:
            continue
        result.append(cluster)

    # Biggest clusters first - a file shared by nine people is a more
    # useful thing to look at than a pair.
    result.sort(key=lambda c: (len(c.uploads), c.size_bytes), reverse=True)
    return result


def copy_graph(clusters: list[CopyCluster]) -> tuple[list[dict], list[dict]]:
    """Turn clusters into a directed graph of who-matched-whom.

    Edge direction is earliest-upload -> later-upload, and the weight is
    how many distinct files the pair share. Two people sharing one file
    is routine; two people sharing six is the thing worth a conversation.
    """
    names: dict[int, str] = {}
    edges: dict[tuple[int, int], int] = {}

    for cluster in clusters:
        source_id, source_name, _ = cluster.uploads[0]
        names[source_id] = source_name
        for target_id, target_name, _ in cluster.uploads[1:]:
            names[target_id] = target_name
            key = (source_id, target_id)
            edges[key] = edges.get(key, 0) + 1

    out_degree: dict[int, int] = {}
    in_degree: dict[int, int] = {}
    for (source_id, target_id), weight in edges.items():
        out_degree[source_id] = out_degree.get(source_id, 0) + weight
        in_degree[target_id] = in_degree.get(target_id, 0) + weight

    nodes = [
        {
            "user_id": user_id,
            "username": username,
            "out_degree": out_degree.get(user_id, 0),
            "in_degree": in_degree.get(user_id, 0),
        }
        for user_id, username in sorted(names.items(), key=lambda kv: kv[1].lower())
    ]
    edge_list = [
        {"source_user_id": source_id, "target_user_id": target_id, "weight": weight}
        for (source_id, target_id), weight in sorted(edges.items(), key=lambda kv: -kv[1])
    ]
    return nodes, edge_list

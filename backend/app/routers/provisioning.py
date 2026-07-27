"""The setup wizard's provisioning endpoints.

Sits alongside the fleet admin routes (same require_admin dependency) but
kept in its own module because it does something none of the others do:
run an external process against a remote machine. Enrolment
(routers/inventory.py) records a shuttle and mints its token; this turns
that shuttle into a working node.
"""

from __future__ import annotations

import asyncio
import os
import tempfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import Shuttle
from app.schemas import (
    DetectedDevices,
    DockerPortOut,
    HardwareScan,
    InstallerUploaded,
    PiProvisionJobStarted,
    PiProvisionRequest,
    ProvisionJobStarted,
    ProvisionJobStatus,
    ProvisionRequest,
    ScanHardwareRequest,
    SshCheckResult,
    SshCredentials,
)
from app.services import provisioning

router = APIRouter(
    prefix="/admin/fleet",
    tags=["provisioning"],
    dependencies=[Depends(require_admin)],
)


def _status(job) -> ProvisionJobStatus:
    return ProvisionJobStatus(
        job_id=job.job_id,
        shuttle_id=job.shuttle_id,
        status=job.status,
        returncode=job.returncode,
        started_at=job.started_at,
        finished_at=job.finished_at,
        log=job.snapshot(),
    )


@router.post(
    "/shuttles/{shuttle_id}/provision",
    response_model=ProvisionJobStarted,
    status_code=status.HTTP_202_ACCEPTED,
)
def provision_shuttle(
    shuttle_id: int,
    payload: ProvisionRequest,
    db: Session = Depends(get_db),
):
    """Start provisioning an already-enrolled shuttle.

    Returns immediately with a job id; the wizard polls the status route
    below for the live log. The shuttle's token is rotated and injected by
    the playbook, so the admin never has to copy it.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shuttle not found")
    try:
        job = provisioning.start_provision(db, shuttle, payload)
    except provisioning.ProvisionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return ProvisionJobStarted(
        job_id=job.job_id, shuttle_id=shuttle_id, status=job.status
    )


@router.get(
    "/shuttles/{shuttle_id}/provision/{job_id}",
    response_model=ProvisionJobStatus,
)
def provision_status(
    shuttle_id: int,
    job_id: str,
    db: Session = Depends(get_db),
):
    """The wizard polls this for status and the accumulated log."""
    job = provisioning.get_job(job_id)
    if job is None or job.shuttle_id != shuttle_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such provisioning job")
    return _status(job)


@router.post(
    "/shuttles/{shuttle_id}/upload-installer",
    response_model=InstallerUploaded,
)
async def upload_installer(
    shuttle_id: int,
    file: UploadFile = File(...),
    ssh_user: str = Form(...),
    ssh_password: str = Form(...),
    ssh_host: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    """Receive a Quartus installer from the admin's browser and drop it on
    the shuttle over scp, so it can be picked straight from their own
    machine instead of being placed there by hand first. Returns the
    remote path, which the wizard then passes as quartus_installer_path.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shuttle not found")
    host = (ssh_host or shuttle.address or "").strip()
    if not host:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No address to reach this shuttle over SSH.")

    # Stream the upload straight to a temp file so a multi-GB installer
    # never sits in memory, then hand it to scp on a worker thread.
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".run")
    try:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            tmp.write(chunk)
        tmp.close()
        try:
            remote = await asyncio.to_thread(
                provisioning.scp_installer,
                host, ssh_user, ssh_password, tmp.name, file.filename or "installer.run",
            )
        except provisioning.ProvisionError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    return InstallerUploaded(path=remote)


@router.post("/shuttles/{shuttle_id}/check-ssh", response_model=SshCheckResult)
def check_ssh_endpoint(shuttle_id: int, payload: SshCredentials, db: Session = Depends(get_db)):
    """Step 1 of the wizard: prove we can actually log into the machine
    before asking anything else, and show what answered."""
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shuttle not found")
    host = (payload.ssh_host or shuttle.address or "").strip()
    if not host:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No address to reach this shuttle over SSH.")
    try:
        ok, message = provisioning.check_ssh(host, payload.ssh_user, payload.ssh_password)
    except provisioning.ProvisionError as exc:
        return SshCheckResult(ok=False, message=str(exc))
    return SshCheckResult(ok=ok, message=message)


@router.post("/shuttles/{shuttle_id}/detect-devices", response_model=DetectedDevices)
def detect_devices_endpoint(shuttle_id: int, payload: SshCredentials, db: Session = Depends(get_db)):
    """Step 2: scan the shuttle over SSH for the USB-Blaster, capture card
    and video nodes, so the operator confirms detected hardware instead of
    typing raw device paths."""
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shuttle not found")
    host = (payload.ssh_host or shuttle.address or "").strip()
    if not host:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No address to reach this shuttle over SSH.")
    try:
        return provisioning.detect_devices(host, payload.ssh_user, payload.ssh_password)
    except provisioning.ProvisionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/shuttles/{shuttle_id}/scan-hardware", response_model=HardwareScan)
def scan_hardware_endpoint(shuttle_id: int, payload: ScanHardwareRequest, db: Session = Depends(get_db)):
    """List the shuttle's devices of one kind, for the diff-based
    HardwareDetector. Reused for USB-Blaster, capture card and video."""
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shuttle not found")
    host = (payload.ssh_host or shuttle.address or "").strip()
    if not host:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No address to reach this shuttle over SSH.")
    try:
        return provisioning.scan_hardware(host, payload.ssh_user, payload.ssh_password, payload.kind)
    except provisioning.ProvisionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/shuttles/{shuttle_id}/scan-docker-ports", response_model=list[DockerPortOut])
def scan_docker_ports_endpoint(shuttle_id: int, payload: SshCredentials, db: Session = Depends(get_db)):
    """Which lab containers docker actually has running on this shuttle,
    and what port each published - what the Deployment form's "Detect"
    button offers instead of a typed-by-hand port number, which is
    exactly how one deployment once ended up pointed at the wrong
    container (Cyclone IV's record held Cyclone V's port)."""
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shuttle not found")
    host = (payload.ssh_host or shuttle.address or "").strip()
    if not host:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No address to reach this shuttle over SSH.")
    try:
        return provisioning.scan_docker_ports(host, payload.ssh_user, payload.ssh_password)
    except provisioning.ProvisionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/pi/provision", response_model=PiProvisionJobStarted, status_code=status.HTTP_202_ACCEPTED)
def provision_pi(payload: PiProvisionRequest):
    """Start provisioning a Raspberry Pi board companion. Unlike a
    shuttle, a Pi isn't enrolled anywhere in this database - it's just an
    IP the operator points at, identified by whichever board's script it
    should run."""
    try:
        job = provisioning.start_pi_provision(payload)
    except provisioning.ProvisionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return PiProvisionJobStarted(job_id=job.job_id, pi_host=payload.pi_host, status=job.status)


@router.get("/pi/provision/{job_id}", response_model=ProvisionJobStatus)
def pi_provision_status(job_id: str):
    job = provisioning.get_pi_job(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such provisioning job")
    return ProvisionJobStatus(
        job_id=job.job_id, shuttle_id=0, status=job.status, returncode=job.returncode,
        started_at=job.started_at, finished_at=job.finished_at, log=job.snapshot(),
    )

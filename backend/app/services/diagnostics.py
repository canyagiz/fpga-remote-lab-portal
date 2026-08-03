"""Why a shuttle went quiet - measured, not guessed.

`last_report_at` is one bit of evidence: reports stopped arriving. It
cannot say why, because not arriving is the only thing it observes. A
machine whose power supply died, one whose network cable was pulled, one
that is mid-reboot, and one whose agent process crashed all produce the
same silence - and all four were reported to admins and students alike
as "has stopped reporting", which names the symptom and nothing else.

This module asks the network instead. A shuttle is a stack of layers,
each one standing on the one below it:

    power + cable -> IP stack -> host OS -> lab container -> agent
                                                               |
                                                     reports to the portal

Every one of those can fail on its own, and a rung can only fail for
reasons that belong to it: if ARP answers, the machine is powered and
cabled whatever else is wrong. So the ladder is walked bottom-up and the
LOWEST rung that failed is what gets named - that is the fault, and
everything above it is merely downstream of it.

Every probe is read-only and bounded: connect() then close, never a byte
of payload, so probing a lab's port cannot start, disturb or occupy a
session, and probing a Pi's GPIO port cannot move a switch. Nothing here
writes to the database.
"""

from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Board, Device, LabDeployment, Shuttle

# Each rung gets its own short deadline: the whole ladder is walked while
# an admin waits on one HTTP request, so even the all-timeouts case has
# to stay in the low seconds.
PING_TIMEOUT = 1.0
CONNECT_TIMEOUT = 0.8
COMMAND_TIMEOUT = 2.0

# Answering here means "an operating system is up on this address".
# Just sshd: `address` points at the container serving the labs, never at
# the Proxmox host, so probing 8006 (the PVE API) would fail on every
# healthy shuttle in the fleet and print a red row for the absence of
# something that was never supposed to be there. Not required either - a
# lab container need not run sshd - so this informs the report rather
# than deciding the verdict; see _verdict().
HOST_PORTS = (22,)

# A diagnosis is a snapshot of the network, and the network moves. Short
# enough that a machine coming back is noticed almost immediately, long
# enough that an admin refreshing the Fleet page, or thirty students
# loading the catalogue, do not each trigger their own round of probes.
CACHE_TTL_SECONDS = 30.0


@dataclass
class Probe:
    """One rung: what was asked, of whom, and what came back.

    `ok is None` means the rung was not applicable rather than failed -
    an off-link address has no meaningful ARP answer, a shuttle with no
    deployment has no lab port to try - and a skipped rung must never
    read as a fault.
    """

    key: str
    label: str
    target: str
    ok: bool | None
    detail: str
    ms: int | None = None


@dataclass
class Diagnosis:
    """The verdict plus the evidence it was drawn from.

    Two messages, deliberately not one. `headline` is for whoever can
    walk to the rack: it names the layer and cites the probe. `student`
    carries no address, port or container name, because a student can act
    on none of it and it is a map of the lab's internals to anyone else.
    """

    code: str
    headline: str
    student: str
    hint: str | None
    probes: list[Probe] = field(default_factory=list)
    checked_at: datetime = field(default_factory=datetime.utcnow)


@dataclass
class _Targets:
    """Everything the probes need, read from the database up front.

    Collected before any socket is touched so that _probe() is pure
    network work. That is what lets a background refresh run in a plain
    thread without carrying a Session across it - sessions are not thread
    safe, and a probe that outlives its request would otherwise hold one
    open for the duration.
    """

    shuttle_id: int
    name: str
    address: str | None
    agent_address: str | None
    lab_ports: list[tuple[str, int]]
    # Whether reports are currently arriving. Carried into the ladder
    # because the verdict for "every rung passed" depends on it: for a
    # silent shuttle that means the agent died, for a reporting one it
    # means nothing is wrong at all. Without this the ladder would
    # cheerfully diagnose a perfectly healthy machine as broken, which is
    # exactly what the admin-triggered probe (callable on any shuttle,
    # not just offline ones) would hit first.
    reporting: bool


# ---- primitives ------------------------------------------------------

_LLADDR = re.compile(r"lladdr\s+([0-9a-f]{2}(?::[0-9a-f]{2}){5})", re.IGNORECASE)


def _run(args: list[str]) -> str:
    """Best-effort stdout. A missing tool or a hung one is not an error
    worth raising: the caller's rung simply becomes "unknown", which the
    verdict already knows how to skip."""
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=COMMAND_TIMEOUT
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _is_on_link(ip: str) -> bool | None:
    """Whether `ip` sits on the portal's own broadcast domain.

    The ARP rung is only meaningful on-link. For an address reached
    through a router the only MAC ever resolved is the router's, so a
    healthy ARP entry would prove the router is up and say nothing
    whatever about the shuttle - which is why an off-link target skips
    that rung instead of passing it.
    """
    out = _run(["ip", "route", "get", ip])
    if not out:
        return None
    return " via " not in out.splitlines()[0]


def _ping_target(ip: str) -> tuple[bool, int]:
    """One ICMP echo. Also the thing that forces an ARP resolution, which
    is why it runs before the neighbour table is read."""
    started = time.monotonic()
    try:
        proc = subprocess.run(
            ["ping", "-n", "-c", "1", "-W", str(int(PING_TIMEOUT)), ip],
            capture_output=True,
            timeout=PING_TIMEOUT + 1.0,
        )
        ok = proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return ok, int((time.monotonic() - started) * 1000)


def _has_mac(ip: str) -> bool:
    """Whether the kernel currently holds a MAC address for `ip`.

    Read only after a packet has been sent at it. An entry in INCOMPLETE
    or FAILED state carries no lladdr: the machine was asked "who has
    this address" and nothing on the wire answered, which is the
    signature of a box that is switched off, unplugged, or behind a dead
    switch port.
    """
    return bool(_LLADDR.search(_run(["ip", "neigh", "show", ip])))


def _tcp(ip: str, port: int) -> tuple[bool, int]:
    """A connect() and an immediate close. No payload is ever sent."""
    started = time.monotonic()
    try:
        with socket.create_connection((ip, port), CONNECT_TIMEOUT):
            ok = True
    except OSError:
        ok = False
    return ok, int((time.monotonic() - started) * 1000)


# ---- gathering targets ----------------------------------------------


def _is_reporting(shuttle: Shuttle) -> bool:
    """Imported here rather than at module scope to break a cycle:
    services/inventory imports this module to record what an agent said,
    so this module cannot import it back at import time. Same shape as
    matching.shuttle_status_is_offline's deferred import."""
    from app.services import inventory

    return inventory.shuttle_status(shuttle) == "online"


def targets_for(db: Session, shuttle: Shuttle) -> _Targets:
    """Which addresses and ports belong to this shuttle.

    The lab ports come from the deployments actually bound to boards on
    this machine, not from a fixed list: a shuttle carries only the
    hardware it carries, and probing a port no board here serves would
    manufacture a failure out of a service that was never meant to run.
    """
    query = (
        select(LabDeployment)
        .join(Board, LabDeployment.board_id == Board.id)
        .join(Device, Device.usb_serial == Board.programmer_serial)
        .where(Device.shuttle_id == shuttle.id, Device.is_present.is_(True))
    )
    ports: dict[int, str] = {}
    for deployment in db.scalars(query):
        # Pin-aware for the same reason deployments._shuttle_holding() is:
        # two USB-Blaster clones can share a serial, and an unpinned match
        # would attribute another machine's board to this one.
        board = deployment.board
        if board.pinned_shuttle_id is not None and board.pinned_shuttle_id != shuttle.id:
            continue
        ports.setdefault(deployment.port, deployment.lab.name if deployment.lab else "lab")

    return _Targets(
        shuttle_id=shuttle.id,
        name=shuttle.name,
        address=shuttle.address,
        agent_address=shuttle.last_report_ip,
        lab_ports=sorted((label, port) for port, label in ports.items()),
        reporting=_is_reporting(shuttle),
    )


# ---- the ladder ------------------------------------------------------


def _probe(t: _Targets) -> Diagnosis:
    """Walk the rungs bottom-up. Pure network work - no Session here."""
    if not t.address:
        return Diagnosis(
            code="no_address",
            headline=f"{t.name} has no address configured, so it cannot be probed",
            student="This lab's hardware is not fully configured yet.",
            hint="Set the shuttle's address on the Fleet page, then diagnose again.",
        )

    probes: list[Probe] = []

    # L3 first, because the echo request is also what makes the kernel
    # resolve the MAC that the L2 rung below reads back.
    ping_ok, ping_ms = _ping_target(t.address)
    on_link = _is_on_link(t.address)

    if on_link:
        mac_ok = _has_mac(t.address)
        probes.append(
            Probe(
                "arp",
                "On the wire (ARP)",
                t.address,
                mac_ok,
                "answered with a MAC address"
                if mac_ok
                else "nothing answered - no MAC address for this IP",
            )
        )
    else:
        mac_ok = None
        probes.append(
            Probe(
                "arp",
                "On the wire (ARP)",
                t.address,
                None,
                "skipped - this address is reached through a router, so ARP "
                "would only prove the router is up",
            )
        )

    probes.append(
        Probe(
            "icmp",
            "Answers ping (ICMP)",
            t.address,
            ping_ok,
            "replied" if ping_ok else "no reply",
            ping_ms,
        )
    )

    host_open: list[int] = []
    for port in HOST_PORTS:
        ok, ms = _tcp(t.address, port)
        if ok:
            host_open.append(port)
        probes.append(
            Probe(
                f"host_tcp_{port}",
                f"Host service on port {port}" + (" (SSH)" if port == 22 else " (Proxmox)"),
                f"{t.address}:{port}",
                ok,
                "accepting connections" if ok else "refused or timed out",
                ms,
            )
        )

    lab_open: list[int] = []
    lab_closed: list[int] = []
    for label, port in t.lab_ports:
        ok, ms = _tcp(t.address, port)
        (lab_open if ok else lab_closed).append(port)
        probes.append(
            Probe(
                f"lab_tcp_{port}",
                f"Lab service for {label} (port {port})",
                f"{t.address}:{port}",
                ok,
                "accepting connections" if ok else "refused or timed out",
                ms,
            )
        )

    # The agent usually lives in its own container, on its own address -
    # so it can be dead while the lab it sits beside is perfectly healthy,
    # and that is precisely the case a "stopped reporting" message is
    # least able to describe. The address is whatever it last reported
    # from; there is nothing to probe before its first report.
    agent_ok: bool | None = None
    if t.agent_address and t.agent_address != t.address:
        agent_ok, agent_ms = _ping_target(t.agent_address)
        probes.append(
            Probe(
                "agent_host",
                "Agent container answers ping",
                t.agent_address,
                agent_ok,
                "replied" if agent_ok else "no reply",
                agent_ms,
            )
        )

    # The agent's own findings ride along, so one panel shows both what
    # was measured from outside and what only the lab host could see.
    probes += agent_probes(t.shuttle_id)

    return _verdict(t, probes, ping_ok, mac_ok, host_open, lab_open, lab_closed, agent_ok)


def _verdict(
    t: _Targets,
    probes: list[Probe],
    ping_ok: bool,
    mac_ok: bool | None,
    host_open: list[int],
    lab_open: list[int],
    lab_closed: list[int],
    agent_ok: bool | None,
) -> Diagnosis:
    """Name the lowest rung that failed.

    Order is the whole point: a machine that is switched off also has a
    dead agent and dead lab ports, and saying "the agent stopped" about
    it would send someone to restart a service on a box that has no
    power. The first branch that matches is therefore the deepest cause,
    and every later branch may assume the earlier ones held.
    """
    name = t.name

    def d(code: str, headline: str, student: str, hint: str) -> Diagnosis:
        return Diagnosis(code, headline, student, hint, probes)

    if not ping_ok and mac_ok is False:
        return d(
            "unreachable",
            f"{name} is not on the network at all - {t.address} answers neither "
            f"ARP nor ping, so nothing on that address is reachable at the link layer.",
            "This lab's hardware is currently disconnected and cannot be reached.",
            f"Check {name} physically: power LED, the ethernet cable at both ends, "
            f"and the switch port it plugs into.",
        )

    if not ping_ok and mac_ok is True:
        return d(
            "ip_unresponsive",
            f"{name} is powered and cabled - {t.address} answers ARP - but it does "
            f"not reply to ping. Its IP stack is wedged or a firewall is dropping traffic.",
            "This lab's hardware is not responding right now.",
            f"The machine is alive at the link layer, so this is software: check "
            f"{name}'s firewall rules and whether its network interface still has "
            f"the expected address.",
        )

    if not ping_ok:
        return d(
            "unreachable",
            f"{name} does not reply to ping at {t.address} and sits behind a router, "
            f"so the link layer could not be checked from here.",
            "This lab's hardware is currently unreachable.",
            f"Check that {name} is powered on and that the route between the portal "
            f"and its subnet is up.",
        )

    if not host_open and not lab_open:
        return d(
            "host_unresponsive",
            f"{name} replies to ping at {t.address} but accepts no TCP connection on "
            f"any port that was tried. The kernel is up; nothing above it is serving yet.",
            "This lab's hardware is starting up or not fully running.",
            f"{name} is most likely mid-boot - wait a minute and diagnose again. If it "
            f"persists, its services failed to start.",
        )

    if agent_ok is False:
        return d(
            "agent_container_down",
            f"{name}'s host is healthy, but the container the agent reports from "
            f"({t.agent_address}) does not answer ping. The agent is not running "
            f"because the machine it runs on is not running.",
            "This lab's hardware is up, but part of its management stack is down.",
            f"Start the agent container on {name} (on Proxmox: `pct start` its agent "
            f"LXC), then check `systemctl status fpga-lab-agent`.",
        )

    if lab_closed and not lab_open:
        ports = ", ".join(str(p) for p in lab_closed)
        return d(
            "lab_service_down",
            f"{name} is up and reachable, but nothing is listening on its lab "
            f"port(s) {ports}. The board's container is stopped or crashed.",
            "This lab's hardware is online, but the lab software is not running.",
            f"On {name}'s lab container run `docker compose ps` and start the board's "
            f"service - the machine itself needs no attention.",
        )

    if lab_closed:
        ports = ", ".join(str(p) for p in lab_closed)
        return d(
            "lab_service_partial",
            f"{name} is up and some lab services answer, but port(s) {ports} do not. "
            f"One board's container is down while the others are fine.",
            "One of this lab's boards is not currently serving.",
            f"On {name}'s lab container, restart just the service bound to port {ports}.",
        )

    # Every rung passed. What that means depends entirely on whether
    # reports are arriving: the same all-green ladder is a healthy
    # machine when it is reporting and a dead agent when it is not.
    if t.reporting:
        return d(
            "healthy",
            f"{name} answers on every layer probed and its reports are arriving. "
            f"Nothing is wrong with the machine itself.",
            "This lab's hardware is online.",
            f"If a lab on {name} is still misbehaving, the fault is above the "
            f"network: check the board's own container logs and the gap report.",
        )

    return d(
        "agent_down",
        f"{name} is fully reachable - it answers ping and every service port tried - "
        f"yet no report has arrived. The agent process itself has stopped, is crash "
        f"looping, or its token is being rejected.",
        "This lab's hardware is online but is not reporting its status.",
        f"On {name}'s agent container: `systemctl status fpga-lab-agent` and "
        f"`journalctl -u fpga-lab-agent -n 50`. A 401 there means the token needs "
        f"rotating from the Fleet page.",
    )


# ---- what the agent saw from inside ---------------------------------

# Last local-health block each shuttle reported, by shuttle id. Held in
# memory rather than a column on purpose: a report lands every few
# seconds, so this is never more stale than one poll, and a stored copy
# would need a background job to keep it honest - the same reasoning that
# keeps shuttle_status and Resolved derived rather than persisted.
_agent_health: dict[int, dict] = {}


def record_agent_health(shuttle_id: int, health: object | None) -> None:
    """Keep what a report said about the lab host's own containers.

    None means the agent did not measure - no lab host configured, or an
    endpoint too old to know the verb - and clears nothing, because a
    silence must not erase the last real finding.
    """
    if health is None:
        return
    _agent_health[shuttle_id] = health.model_dump() if hasattr(health, "model_dump") else health


def agent_probes(shuttle_id: int) -> list[Probe]:
    """The agent's findings, in the same shape as this module's own.

    Rendering is deliberately shared: an admin should not have to learn
    two vocabularies for "what is wrong with this shuttle" just because
    one rung was measured through a socket and another through a report.
    """
    health = _agent_health.get(shuttle_id)
    if not health:
        return []

    if health.get("error"):
        return [
            Probe(
                "agent_lab_host",
                "Lab host self-check",
                "via agent",
                False,
                f"could not be asked: {health['error']}",
            )
        ]

    if not health.get("docker_ok"):
        return [
            Probe(
                "agent_docker",
                "Docker daemon on the lab host",
                "via agent",
                False,
                "not responding - no board container can be running",
            )
        ]

    probes: list[Probe] = []
    for service in health.get("services") or []:
        name = service.get("name") or "?"
        state = service.get("state") or "unknown"
        bad = service.get("bad_mounts") or []
        if state == "absent":
            # Not a fault: a shuttle only runs containers for the boards
            # it physically carries.
            continue
        if bad:
            detail = "; ".join(
                f"{m.get('dest')} is "
                + (
                    "an empty directory Docker invented - the device was never passed through"
                    if m.get("problem") == "empty_directory"
                    else f"missing its source {m.get('source')}"
                )
                for m in bad
            )
            probes.append(Probe(f"agent_mounts_{name}", f"Board devices for {name}", name, False, detail))
        elif state != "running":
            probes.append(Probe(f"agent_state_{name}", f"Container {name}", name, False, f"state is {state}"))
        else:
            probes.append(Probe(f"agent_state_{name}", f"Container {name}", name, True, "running, devices present"))
    return probes


def agent_fault(shuttle_id: int) -> Diagnosis | None:
    """A verdict built only from what the agent reported, no probing.

    This is what makes a shuttle that is ONLINE and answering still able
    to say something is wrong: the network ladder would find every rung
    green, because from outside there is genuinely nothing to see.
    """
    probes = agent_probes(shuttle_id)
    broken = [p for p in probes if p.ok is False]
    if not broken:
        return None

    mounts = [p for p in broken if p.key.startswith("agent_mounts_")]
    if mounts:
        return Diagnosis(
            code="lab_devices_missing",
            headline=(
                "Reachable and reporting, but a board device never reached its "
                "container: " + "; ".join(p.detail for p in mounts)
            ),
            student="Part of this lab's hardware is not available right now.",
            hint=(
                "Docker silently creates an empty directory when a bind-mounted "
                "device is absent, so the container starts and only the code that "
                "opens the device fails. Check the device is plugged in and that "
                "the shuttle's .env points at the right /dev path, then recreate "
                "that service."
            ),
            probes=probes,
        )

    return Diagnosis(
        code="lab_container_unhealthy",
        headline="Reachable and reporting, but " + "; ".join(f"{p.label}: {p.detail}" for p in broken),
        student="This lab's hardware is online, but part of it is not running.",
        hint="Check the affected service on the lab host.",
        probes=probes,
    )


# ---- cache + entry points -------------------------------------------

_cache: dict[int, Diagnosis] = {}
_inflight: set[int] = set()
_lock = threading.Lock()


def _fresh(shuttle_id: int) -> Diagnosis | None:
    with _lock:
        found = _cache.get(shuttle_id)
    if found is None:
        return None
    age = (datetime.utcnow() - found.checked_at).total_seconds()
    return found if age <= CACHE_TTL_SECONDS else None


def _store(shuttle_id: int, diagnosis: Diagnosis) -> None:
    with _lock:
        _cache[shuttle_id] = diagnosis


def diagnose(db: Session, shuttle: Shuttle, *, force: bool = False) -> Diagnosis:
    """Probe now (or reuse a fresh result) and return the verdict.

    Blocks for as long as the ladder takes. Only ever called from a
    request an admin made on purpose - the paths that are merely
    *displaying* a fault use diagnose_cached() instead.
    """
    if not force:
        cached = _fresh(shuttle.id)
        if cached is not None:
            return cached
    result = _probe(targets_for(db, shuttle))
    _store(shuttle.id, result)
    return result


def diagnose_cached(db: Session, shuttle: Shuttle) -> Diagnosis | None:
    """A fresh verdict if one exists, otherwise None - and a refresh
    started in the background either way.

    This is the version every student-facing path uses. Rendering a lab
    catalogue must never block on a network probe: a shuttle that is off
    would make every visitor wait out the timeouts, turning one dead
    machine into a slow site for everyone. So the first request after a
    fault returns the generic wording, and the probe it kicked off makes
    the next one specific.
    """
    cached = _fresh(shuttle.id)
    if cached is not None:
        return cached
    _refresh_async(targets_for(db, shuttle))
    return None


def _refresh_async(t: _Targets) -> None:
    """Run the ladder off the request thread, at most once at a time per
    shuttle. Without the in-flight guard, a burst of page loads during an
    outage would each start their own set of probes."""
    with _lock:
        if t.shuttle_id in _inflight:
            return
        _inflight.add(t.shuttle_id)

    def run() -> None:
        try:
            _store(t.shuttle_id, _probe(t))
        finally:
            with _lock:
                _inflight.discard(t.shuttle_id)

    threading.Thread(target=run, name=f"diagnose-{t.shuttle_id}", daemon=True).start()

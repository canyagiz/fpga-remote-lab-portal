"""Which colliding USB devices can safely have their EEPROM serial rewritten.

This table has to stay in sync BY HAND with `REBRANDABLE`/`REFUSED` in the
`fpga-remote-lab-agent` repo's `tools/usb_rebrand.py` - that script is what
actually performs the rewrite (over SSH, on the physical shuttle host; the
portal itself never touches hardware, see classify()'s docstring). Two
repos, one small table: acceptable here only because it changes rarely and
getting it wrong just means an admin sees an incorrect "not supported"
label, never a bad write - the portal has no way to execute anything on
the hardware, so the actual safety backstop still lives in usb_rebrand.py
itself.

Deliberately an allowlist, not a "block known-bad, allow everything
else" list: a colliding device outside this table is unknown silicon we
have not verified is FTDI-compatible, so it is refused by default rather
than offered and found to fail on someone's actual hardware (the Magewell
capture cards are the concrete case this guards - a completely different
chip family with no known-safe rewrite path, see
project_usb_serial_rebrand_tool memory for how that was ruled out).
"""

from __future__ import annotations

REBRANDABLE: dict[tuple[str, str], str] = {
    ("09fb", "6001"): "altera-usb-blaster",
    ("0403", "6001"): "ftdi-ft232-generic",
}

REFUSED: dict[tuple[str, str], str] = {
    ("0403", "6010"): (
        "Digilent on-board programmer (Arty Z7) - soldered to the board and "
        "matched by serial in Digilent's own tooling; rewriting it would risk "
        "breaking board identification with no way to swap the chip out."
    ),
}


def classify(vendor_id: str, product_id: str) -> tuple[bool, str | None]:
    """Return (rebrandable, reason). reason is set only when not rebrandable."""
    key = (vendor_id.lower(), product_id.lower())
    if key in REBRANDABLE:
        return True, None
    if key in REFUSED:
        return False, REFUSED[key]
    return False, (
        f"Unrecognised chip ({vendor_id}:{product_id}) - not a known FTDI "
        "cable, so there is no verified-safe way to rewrite its EEPROM."
    )

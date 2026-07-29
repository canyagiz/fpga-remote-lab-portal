"""Drive the rendered patch-agent-conf.py against the two agent.conf
shapes it will actually meet - one written before repo sections existed,
one written by the current agent.conf.j2 - and check that it adds the
block once, leaves everything else alone, and is idempotent."""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATES = str(Path(__file__).resolve().parent.parent / "templates")
env = Environment(loader=FileSystemLoader(TEMPLATES), undefined=StrictUndefined,
                  keep_trailing_newline=True)

OLD_CONF = """# Managed by the provisioning wizard - do not edit by hand.
[agent]
master_url = http://10.30.70.24:8000
interval_seconds = 30

# ACTIVE JTAG probing. Off, and it must stay off.
include_jtag = false

# Internal HTTP to the portal - no certificate to verify on this hop.
verify_tls = false
"""

NEW_CONF = env.get_template("agent.conf.j2").render(
    portal_master_url="http://10.30.70.24:8000",
    agent_interval_seconds=30,
    agent_include_jtag=False,
    agent_verify_tls=False,
    agent_repo_check_interval_seconds=300,
    hardware_update_ssh_host="10.30.70.23",
)

script = env.get_template("patch-agent-conf.py.j2").render(
    inventory_hostname="shuttle13",
    agent_repo_check_interval_seconds=300,
    hardware_update_ssh_host="10.30.70.27",
)

failed = False


def check(label, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'} {label}{'' if ok else ' - ' + detail}")
    if not ok:
        failed = True


for label, conf in (("no repo sections yet", OLD_CONF), ("written by agent.conf.j2", NEW_CONF)):
    with tempfile.TemporaryDirectory() as tmp:
        conf_path = Path(tmp) / "agent.conf"
        conf_path.write_text(conf)
        runner = Path(tmp) / "patch.py"
        runner.write_text(script.replace("/etc/fpga-lab-agent/agent.conf", str(conf_path)))

        first = subprocess.run([sys.executable, runner], capture_output=True, text=True)
        after = conf_path.read_text()
        check(f"[{label}] first run patches", "patched" in first.stdout, first.stdout + first.stderr)
        check(f"[{label}] agent section untouched",
              "master_url = http://10.30.70.24:8000" in after and "interval_seconds = 30" in after)
        check(f"[{label}] points at the new lab address", "ssh_host = 10.30.70.27" in after)
        check(f"[{label}] exactly one [repo:hardware]",
              len(re.findall(r"^\[repo:hardware\]$", after, re.M)) == 1,
              after)
        check(f"[{label}] exactly one [repo:agent]",
              len(re.findall(r"^\[repo:agent\]$", after, re.M)) == 1)
        check(f"[{label}] exactly one repo_check_interval_seconds",
              len(re.findall(r"^repo_check_interval_seconds", after, re.M)) == 1,
              after)

        second = subprocess.run([sys.executable, runner], capture_output=True, text=True)
        check(f"[{label}] second run is a no-op", "unchanged" in second.stdout,
              second.stdout + second.stderr)
        check(f"[{label}] second run changed nothing", conf_path.read_text() == after)

sys.exit(1 if failed else 0)

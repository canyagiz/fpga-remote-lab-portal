"""Render the two agent templates in both branches - a shuttle whose lab
container has a fixed address, and a DHCP one that gets no [repo:hardware]
section at all - so a Jinja mistake surfaces here rather than halfway
through provisioning a real machine."""

import os
import re
import sys

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

env = Environment(
    loader=FileSystemLoader(TEMPLATES),
    undefined=StrictUndefined,
    keep_trailing_newline=True,
)

BASE = dict(
    inventory_hostname="shuttle13",
    portal_master_url="http://10.30.70.24:8000",
    agent_token="frl_13_test",
    agent_interval_seconds=60,
    agent_include_jtag=False,
    agent_verify_tls=False,
    agent_repo_check_interval_seconds=300,
    agent_repo_url="https://github.com/canyagiz/fpga-remote-lab-agent.git",
    agent_repo_ref="main",
)

failed = False
for label, host in (("static lab_ip", "10.30.70.23"), ("dhcp lab_ip", "")):
    for name in ("agent.conf.j2", "configure-agent.sh.j2"):
        out = env.get_template(name).render(**BASE, hardware_update_ssh_host=host)
        # Anchored: the else branch explains the missing section in a
        # comment that mentions "[repo:hardware]" by name, and an
        # unanchored search would happily match that instead.
        has_repo = re.search(r"^\[repo:hardware\]$", out, re.M) is not None
        has_key = "hardware_update_key" in out
        want = bool(host)
        ok = (has_repo == want) if name == "agent.conf.j2" else (has_key == want)
        print(f"{'ok  ' if ok else 'FAIL'} {label:14} {name:24} "
              f"repo_section={has_repo} key_install={has_key}")
        if not ok:
            failed = True
        if name == "agent.conf.j2" and want:
            assert f"ssh_host = {host}" in out, "ssh_host not rendered"
        if name == "configure-agent.sh.j2":
            assert ("openssh-client" in out) == want, "openssh-client gating is wrong"

sys.exit(1 if failed else 0)

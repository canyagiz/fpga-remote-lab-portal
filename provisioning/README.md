# Shuttle provisioning engine

The command-line engine behind the fleet **setup wizard**. Given a fresh
machine that already runs Proxmox VE and is reachable over SSH, it turns
that machine into a working *shuttle* — a node that runs the lab
containers for its attached boards and an agent that reports them to the
central portal — **without any golden image**. Everything is pulled at
run time from GitHub, Docker's own channels, and (for Intel boards only)
an operator-supplied Quartus installer.

This is Phase 1 of the wizard: the automation, driven from a terminal.
The portal endpoint (Phase 2) and the browser wizard UI (Phase 3) call
this same playbook; getting it right here is what makes those thin.

## The shape of what it builds

```
     you / the portal
            │  ssh (root/password on first contact, then a key)
            ▼
   ┌───────────────────  shuttle (Proxmox VE host)  ────────────────────┐
   │                                                                    │
   │  LXC: lab (docker)                   LXC: agent                    │
   │  ├─ Docker Engine (get.docker.com)   ├─ git clone agent repo       │
   │  ├─ git clone hardware repo          ├─ /etc/fpga-lab-agent/       │
   │  ├─ build|pull board images          │    agent.conf + agent.env   │
   │  ├─ Quartus (Intel boards, BYO)      ├─ systemd: fpga-lab-agent    │
   │  └─ docker compose up <boards>       │                       │     │
   │       ▲                              │                       │     │
   │       │  ssh, forced command only    │                       │     │
   │       └──── (status | update) ───────┘                       │     │
   └──────────────────────────────────────────────────────────────┼─────┘
                                                                  │ phone-home
                                                                  ▼
                                                    central portal  /inventory/report
```

Nothing here is copied from the master. A new adopter of the open-source
project runs the same engine against their own machine and pulls the same
public sources — there is no 10 GB blob anyone has to host.

## Why no golden image

- A monolithic snapshot has to live *somewhere* we host, which makes us a
  single point of failure and is poor open-source hygiene. `git`, `apt`
  and `docker pull` come from CDNs, resume on failure, and are
  independently verifiable.
- The only thing that genuinely resists this is **Quartus** — Intel/Altera
  gate the download behind an account and EULA, so it cannot be fetched by
  script. That one artifact is **bring-your-own-license**: the operator
  places their licensed installer on the shuttle and points
  `quartus_installer_path` at it. Arty (Xilinx) needs none of this — its
  toolchain (openFPGALoader + openocd) is open source and baked into the
  `fpga-lab-z7` image from the hardware repo's `Dockerfile.z7`.

## How remote updates reach a shuttle

Once a shuttle is provisioned, nobody should have to SSH into it to ship
a lab change. The Fleet page shows each managed git repo's distance from
GitHub, and an admin clicking **Update** there is what applies it. The
plumbing behind that button is set up here, and it is worth understanding
before changing any of it.

Two repos are watched, and they are reached very differently:

| repo | where the checkout is | how the agent reaches it |
| --- | --- | --- |
| `agent` | the agent container itself | local `git` — no key, no network hop |
| `hardware` | the **lab** container | SSH, with the key this playbook generates |

The agent cannot simply run `git` and `docker` on the lab container's
checkout, because it deliberately has no view of it: the two are separate
LXCs, and the agent's systemd unit runs under `ProtectSystem=strict` with
no docker socket. That separation is the point — a compromised
hardware-scanning process must not be able to touch the boards or the
sessions running on them.

So the playbook opens exactly one hole in that wall, and makes it as
narrow as an SSH key can be:

1. It generates a per-shuttle ed25519 keypair, cached in
   `local_secrets_dir` on the controller so re-running the playbook does
   not rotate a key the lab container already trusts.
2. The **public** half goes into the lab container's
   `authorized_keys` — behind `command="/opt/fpga-lab/deploy/agent-ssh-endpoint.sh"`
   plus `restrict`, `no-pty` and friends. A *forced command* means the
   requested command is ignored: whatever the caller asks for, sshd runs
   that one script, with the request left in `$SSH_ORIGINAL_COMMAND` for
   the script to accept or refuse. The script accepts exactly two words,
   `status` and `update`, and refuses everything else.
3. The **private** half goes into the agent container at
   `/etc/fpga-lab-agent/hardware_update_key`, mode 0600, and the staged
   copies on the shuttle are shredded.

The worth of that key if it is ever stolen is therefore "run one of two
fixed actions against this one lab container" — never a shell, never
`scp`, never a port forward.

`ssh_host` for this hop is the lab container's address, which is only
known ahead of time when `lab_ip` is static. A DHCP shuttle gets **no**
`[repo:hardware]` section in `agent.conf` at all; the agent then reports
only its own repo and nothing else breaks. Give that shuttle a static
`lab_ip` and re-run, or add the section by hand once its address is
known.

### Retrofitting a shuttle that predates this

A shuttle provisioned before any of the above exists on the Fleet page
with its repo column reading *none configured*. Re-running
`provision_shuttle.yml` at it would work, but it would also re-run
`configure-lab.sh` — which pulls the hardware repo and calls
`docker compose up`, restarting the boards of a machine that is working
fine. `enable_fleet_updates.yml` does only the missing part:

```bash
ansible-playbook -i inventory/hosts.ini enable_fleet_updates.yml \
  -l shuttle13 -e lab_ip=10.30.70.27 --ask-pass
```

`lab_ip` here is the **lab container's** address as seen from the agent
container on that same shuttle — not the shuttle's own address, and not
the portal's. Omit it only if the shuttle's `host_vars` already carries
it. The play adds the key, installs `openssh-client` if the agent
container lacks it, patches the `[repo:*]` sections into the existing
`agent.conf` (keeping a `.bak`, and leaving `master_url` and the
intervals exactly as that shuttle has been running them), and restarts
`fpga-lab-agent`. Running it twice changes nothing the second time.

## Prerequisites (the one manual, physical step)

The shuttle must already have **Proxmox VE installed and SSH reachable**.
Installing the hypervisor itself is an ISO/boot-time job, not something
done idempotently over SSH — so it stays outside the wizard. Everything
above that line is automated here.

## Usage

```bash
cd provisioning
# 1. describe the shuttle: copy the example and fill in its hardware
cp inventory/host_vars/shuttle13.yml.example inventory/host_vars/shuttle13.yml
$EDITOR inventory/host_vars/shuttle13.yml

# 2. run it (the token is injected, never stored in a file you commit)
ansible-playbook -i inventory/hosts.ini provision_shuttle.yml \
  -l shuttle13 \
  -e "agent_token=frl_13_xxxxxxxx" \
  --ask-pass                      # SSH password entered in the wizard
```

The portal calls this the same way, passing `agent_token` from a freshly
rotated token and the SSH credentials from the wizard form. It never has
to show the token to a human.

## The one part that is not cookie-cutter

Which USB device is which board depends on physical cabling, so the
per-shuttle device map (`device_map`, `board_uart` in host_vars) cannot be
guessed — it is what the wizard's **"detected devices"** step produces.
Prefer the stable udev symlinks (see `udev/` in the hardware repo) over
raw `/dev/bus/usb/...` paths, which renumber on replug.

## Files

| Path | What it is |
|------|------------|
| `provision_shuttle.yml` | the play: preflight → lab LXC → agent LXC → verify |
| `enable_fleet_updates.yml` | retrofit only the update hop onto an already-built shuttle |
| `tasks/hardware_update_key.yml` | the key + forced command, shared by both plays |
| `templates/patch-agent-conf.py.j2` | adds the `[repo:*]` sections to an existing `agent.conf` |
| `tests/` | render the templates and drive the patcher; plain `python3 tests/<file>.py` |
| `group_vars/all.yml` | fleet-wide defaults (repos, portal URL, LXC sizing) |
| `inventory/host_vars/*.yml` | one file per shuttle: connection + hardware map |
| `templates/lab.env.j2` | renders the hardware repo's `.env` from the device map |
| `templates/configure-lab.sh.j2` | runs *inside* the lab LXC: docker, clone, build, up |
| `templates/agent.conf.j2` / `agent.env.j2` | agent config; token kept out of world-readable files |
| `templates/configure-agent.sh.j2` | runs *inside* the agent LXC: clone, install, enable |
| `<local_secrets_dir>/<shuttle>_hardware_update_key` | not in this repo — the cached update keypair, see [How remote updates reach a shuttle](#how-remote-updates-reach-a-shuttle) |

No Ansible Galaxy collections are required — the play drives Proxmox
through the `pct` CLI over the SSH connection, exactly as an admin would.

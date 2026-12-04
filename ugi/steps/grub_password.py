"""Optional GRUB password.

Protects editing boot entries and the GRUB console, the usual way to get a
root shell with physical access, without adding a second prompt to normal
boots: those still only ask for the disk passphrase.

How:
- 01_ugi_password defines the GRUB superuser and its PBKDF2 password hash.
- 04_ugi_unrestricted prefixes the $menuentry_id_option variable (used by every
  entry 10_linux generates) with --unrestricted, so those entries boot without
  the password. It is a new file, so GRUB updates can't silently undo it.
- GRUB_DISABLE_SUBMENU=y: an unrestricted *submenu* would let anyone edit the
  entries inside it, so 10_linux puts every kernel at the top level instead.
- The grub-btrfs snapshot submenu stays protected: booting a snapshot asks for
  the GRUB password.

After grub-mkconfig the result is verified; if anything looks wrong, the
password is removed again rather than risk a password prompt on every boot.
"""

from __future__ import annotations

import getpass

from ..context import Context
from ..log import LOG

GRUB_USER = "root"
MIN_LENGTH = 8
PASSWORD_SCRIPT = "/etc/grub.d/01_ugi_password"
UNRESTRICT_SCRIPT = "/etc/grub.d/04_ugi_unrestricted"
GRUB_CFG = "/boot/grub/grub.cfg"
GRUB_BTRFS_CFG = "/boot/grub/grub-btrfs.cfg"


def password_script(pbkdf2_hash: str) -> str:
    return f"""#!/bin/sh
# Ultimate Gentoo Installer: GRUB superuser. Protects editing boot entries and
# the GRUB console. Remove this file and run grub-mkconfig to turn it off.
cat <<'EOF'
set superusers="{GRUB_USER}"
password_pbkdf2 {GRUB_USER} {pbkdf2_hash}
EOF
"""


UNRESTRICT_SCRIPT_TEXT = """#!/bin/sh
# Ultimate Gentoo Installer: normal boot entries need no GRUB password.
# Every entry from 10_linux uses $menuentry_id_option, so prefixing it with
# --unrestricted makes them bootable; editing them still needs the password.
# GRUB_DISABLE_SUBMENU=y (in /etc/default/grub) matters: an unrestricted
# submenu would let anyone edit the entries inside it.
cat <<'EOF'
menuentry_id_option="--unrestricted $menuentry_id_option"
EOF
"""


def parse_hash(output: str) -> str | None:
    for token in output.split():
        if token.startswith("grub.pbkdf2."):
            return token
    return None


def config_problems(texts: list[str]) -> list[str]:
    """Check the generated GRUB config(s). Returns problems; empty means safe to keep."""
    lines = [line for text in texts for line in text.splitlines()]
    problems = []
    if not any(line.strip().startswith("set superusers=") for line in lines):
        problems.append("the GRUB superuser is missing from grub.cfg")
    if not any(line.strip().startswith('menuentry_id_option="--unrestricted') for line in lines):
        problems.append("the --unrestricted setting is missing from grub.cfg")
    for line in lines:
        if line.lstrip().startswith("submenu ") and ("menuentry_id_option" in line or "--unrestricted" in line):
            problems.append(f"a submenu would be unprotected (anyone could edit its entries): {line.strip()[:80]}")
    top_entries = [line for line in lines if line.startswith("menuentry ")]
    if not top_entries:
        problems.append("no top-level boot entries found")
    for line in top_entries:
        if "$menuentry_id_option" not in line and "--unrestricted" not in line:
            problems.append(f"a normal boot entry would ask for the GRUB password: {line.strip()[:80]}")
    return problems


def _ask_password() -> str:
    print()
    print(f"GRUB password (user name '{GRUB_USER}'). Needed only to edit boot entries, use the")
    print("GRUB console, or boot a snapshot. Normal boots don't ask for it.")
    while True:
        first = getpass.getpass("GRUB password: ")
        if len(first) < MIN_LENGTH:
            print(f"Use at least {MIN_LENGTH} characters.")
            continue
        if getpass.getpass("Repeat GRUB password: ") != first:
            print("The passwords don't match, try again.")
            continue
        return first


def run(ctx: Context) -> None:
    if not ctx.cfg.security.grub_password:
        return
    r, t = ctx.run, ctx.target
    pw = "" if ctx.dry_run else _ask_password()
    r.comment("GRUB password: hashed with grub-mkpasswd-pbkdf2 (the password itself is never logged)")
    out = r.output(["grub-mkpasswd-pbkdf2"], chroot=True, input_text=f"{pw}\n{pw}\n",
                   placeholder="PBKDF2 hash of your password is grub.pbkdf2.sha512.600000.<HASH>")
    del pw
    pbkdf2 = parse_hash(out)
    if not pbkdf2:
        LOG.warning("Could not create the GRUB password hash; the GRUB password was NOT set.")
        return

    r.write_file(t(PASSWORD_SCRIPT), password_script(pbkdf2), mode=0o700)
    r.write_file(t(UNRESTRICT_SCRIPT), UNRESTRICT_SCRIPT_TEXT, mode=0o755)
    r.set_kv(t("/etc/default/grub"), "GRUB_DISABLE_SUBMENU", "y")
    r.run(["grub-mkconfig", "-o", GRUB_CFG], chroot=True)

    if ctx.dry_run:
        return
    texts = [t(p).read_text(errors="replace") for p in (GRUB_CFG, GRUB_BTRFS_CFG) if t(p).exists()]
    problems = config_problems(texts)
    if not problems:
        LOG.info("GRUB password set (user name '%s'). Normal boots don't ask for it.", GRUB_USER)
        return
    for p in problems:
        LOG.warning("GRUB password check: %s", p)
    LOG.warning("Removing the GRUB password again so normal boots keep working without it.")
    r.run(["rm", "-f", PASSWORD_SCRIPT, UNRESTRICT_SCRIPT], chroot=True)
    r.run(["grub-mkconfig", "-o", GRUB_CFG], chroot=True)

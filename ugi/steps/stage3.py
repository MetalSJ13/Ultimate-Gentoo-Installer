"""Download, verify and extract the stage3 tarball."""

from __future__ import annotations

import re

from ..context import Context
from ..errors import UgiError
from ..log import LOG
from .preflight import GENTOO_KEY

STAGE3_BASE = "https://distfiles.gentoo.org/releases/amd64/autobuilds/current-stage3-amd64-desktop-openrc"
STAGE3_INDEX = "latest-stage3-amd64-desktop-openrc.txt"
STAGE3_RE = re.compile(r"stage3-amd64-desktop-openrc-[0-9TZ]+\.tar\.xz")


def run(ctx: Context) -> None:
    ctx.run.comment("Stage3: download, verify, extract")
    work = ctx.target("/.ugi-download")
    gnupg = work / "gnupg"
    env = {"GNUPGHOME": str(gnupg)}
    ctx.run.run(["mkdir", "-p", "-m", "700", str(gnupg)])
    ctx.run.run(["gpg", "--batch", "--quiet", "--import", GENTOO_KEY], env=env)

    index = work / "index.txt"
    ctx.run.run(["curl", "-fsSL", "--retry", "3", "-o", str(index), f"{STAGE3_BASE}/{STAGE3_INDEX}"])
    ctx.run.run(["gpg", "--batch", "--verify", str(index)], env=env)

    if ctx.dry_run:
        name = "<STAGE3_FILE>"
    else:
        match = STAGE3_RE.search(index.read_text(errors="replace"))
        if not match:
            raise UgiError("Could not find the stage3 file name in the signed index.")
        name = match.group(0)
    LOG.info("Stage3: %s", name)

    tarball = work / name
    ctx.run.run(["curl", "-fSL", "--retry", "3", "-o", str(tarball), f"{STAGE3_BASE}/{name}"])
    ctx.run.run(["curl", "-fsSL", "--retry", "3", "-o", f"{tarball}.asc", f"{STAGE3_BASE}/{name}.asc"])
    ctx.run.run(["gpg", "--batch", "--verify", f"{tarball}.asc", str(tarball)], env=env)

    ctx.run.run(["tar", "xpf", str(tarball), "--xattrs-include=*.*", "--numeric-owner", "-C", str(ctx.mnt)])
    ctx.run.run(["rm", "-rf", str(work)])

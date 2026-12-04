"""Download, verify and extract the stage3 tarball."""

from __future__ import annotations

import re

from ..context import Context
from ..errors import UgiError
from ..log import LOG
from .preflight import GENTOO_KEY

AUTOBUILDS = "https://distfiles.gentoo.org/releases/amd64/autobuilds"


def stage3_urls(flavor: str) -> tuple[str, str, re.Pattern[str]]:
    """(directory URL, index file name, file name pattern) for e.g. 'desktop-openrc'."""
    return (f"{AUTOBUILDS}/current-stage3-amd64-{flavor}",
            f"latest-stage3-amd64-{flavor}.txt",
            re.compile(rf"stage3-amd64-{re.escape(flavor)}-[0-9TZ]+\.tar\.xz"))


def run(ctx: Context) -> None:
    ctx.run.comment("Stage3: download, verify, extract")
    STAGE3_BASE, STAGE3_INDEX, STAGE3_RE = stage3_urls(ctx.init.stage3_flavor)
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

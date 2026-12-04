"""Listing candidate target disks for the guided menu."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

MIN_DISK_BYTES = 40 * 1024**3
LSBLK_CMD = ["lsblk", "-J", "-b", "-d", "-o", "PATH,SIZE,MODEL,TYPE,RM,ROTA,TRAN"]
LIVE_MOUNTS = ("/run/initramfs/live", "/mnt/cdrom")


@dataclass
class Disk:
    path: str
    size: int
    model: str = ""
    rotational: bool = False
    removable: bool = False
    transport: str = ""
    live_medium: bool = False

    @property
    def usable(self) -> bool:
        return not self.live_medium and self.size >= MIN_DISK_BYTES

    @property
    def problem(self) -> str:
        if self.live_medium:
            return "holds the live install medium"
        if self.size < MIN_DISK_BYTES:
            return "smaller than 40 GiB"
        return ""

    def label(self) -> str:
        kind = "HDD" if self.rotational else "SSD"
        extra = [kind]
        if self.transport:
            extra.append(self.transport.upper())
        if self.removable:
            extra.append("removable")
        return f"{self.path:<14} {human_size(self.size):>9}  {self.model or '-'}  ({', '.join(extra)})"


def human_size(n: int) -> str:
    for unit, div in (("TiB", 1024**4), ("GiB", 1024**3), ("MiB", 1024**2)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{n} B"


def _flag(value: object) -> bool:
    # lsblk prints booleans in newer versions and "0"/"1" strings in older ones
    if isinstance(value, str):
        return value.strip() in ("1", "true")
    return bool(value)


def parse_lsblk(text: str) -> list[Disk]:
    data = json.loads(text)
    disks: list[Disk] = []
    for dev in data.get("blockdevices", []):
        path = dev.get("path") or ""
        if dev.get("type") != "disk" or path.startswith(("/dev/zram", "/dev/ram", "/dev/loop")):
            continue
        try:
            size = int(dev.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        disks.append(Disk(
            path=path,
            size=size,
            model=(dev.get("model") or "").strip(),
            rotational=_flag(dev.get("rota")),
            removable=_flag(dev.get("rm")),
            transport=dev.get("tran") or "",
        ))
    return disks


def _parent_disk(source: str) -> str:
    out = subprocess.run(["lsblk", "-no", "PKNAME", source], capture_output=True, text=True).stdout.split()
    return f"/dev/{out[0]}" if out else source


def live_medium_disks() -> set[str]:
    found: set[str] = set()
    for mnt in LIVE_MOUNTS:
        src = subprocess.run(["findmnt", "-no", "SOURCE", mnt], capture_output=True, text=True).stdout.strip()
        if src:
            found.add(_parent_disk(src))
    return found


def list_disks() -> list[Disk]:
    try:
        out = subprocess.run(LSBLK_CMD, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    disks = parse_lsblk(out)
    live = live_medium_disks()
    for d in disks:
        d.live_medium = d.path in live
    return disks

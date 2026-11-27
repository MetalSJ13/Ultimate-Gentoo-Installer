"""Hardware detection. All readers take a root path so tests can use a fake /sys and /proc."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .log import LOG

# PCI display classes: 0x0300 VGA, 0x0302 3D controller, 0x0380 other display
DISPLAY_CLASSES = ("0x0300", "0x0302", "0x0380")

# PCI vendor ID -> VIDEO_CARDS values
VENDOR_VIDEO_CARDS = {
    "0x8086": ["intel"],
    "0x1002": ["amdgpu", "radeonsi"],
    "0x10de": ["nvidia"],
    "0x1af4": ["virgl"],    # virtio-gpu (QEMU/KVM)
    "0x1b36": ["qxl"],      # QXL (QEMU/SPICE)
    "0x15ad": ["vmware"],   # VMware SVGA
}


@dataclass
class Hardware:
    threads: int
    ram_mib: int
    cpu_vendor: str                     # "intel" | "amd" | "unknown"
    video_cards: list[str] = field(default_factory=list)
    binhost_level: str = "x86-64"       # "x86-64-v3" if supported
    uefi: bool = True
    arch: str = "x86_64"

    @property
    def ram_gib(self) -> int:
        return self.ram_mib // 1024

    def summary(self) -> str:
        return (
            f"{self.arch}, {self.cpu_vendor} CPU, {self.threads} threads, {self.ram_gib} GiB RAM, "
            f"VIDEO_CARDS='{' '.join(self.video_cards) or '-'}', binhost level {self.binhost_level}, "
            f"{'UEFI' if self.uefi else 'BIOS'}"
        )


def detect_video_cards(root: Path = Path("/")) -> list[str]:
    cards: list[str] = []
    pci = root / "sys/bus/pci/devices"
    if not pci.is_dir():
        return cards
    for dev in sorted(pci.iterdir()):
        try:
            cls = (dev / "class").read_text().strip()
            vendor = (dev / "vendor").read_text().strip()
        except OSError:
            continue
        if not cls.startswith(DISPLAY_CLASSES):
            continue
        values = VENDOR_VIDEO_CARDS.get(vendor)
        if values is None:
            LOG.warning("Unknown display device vendor %s at %s", vendor, dev.name)
            continue
        for v in values:
            if v not in cards:
                cards.append(v)
    return cards


def detect_cpu_vendor(root: Path = Path("/")) -> str:
    try:
        text = (root / "proc/cpuinfo").read_text()
    except OSError:
        return "unknown"
    if "GenuineIntel" in text:
        return "intel"
    if "AuthenticAMD" in text:
        return "amd"
    return "unknown"


def detect_threads(root: Path = Path("/")) -> int:
    try:
        count = sum(1 for line in (root / "proc/cpuinfo").read_text().splitlines() if line.startswith("processor"))
    except OSError:
        count = 0
    return count or os.cpu_count() or 1


def detect_ram_mib(root: Path = Path("/")) -> int:
    try:
        for line in (root / "proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def detect_binhost_level() -> str:
    """'x86-64-v3' if glibc's loader reports the CPU supports it, else 'x86-64'."""
    for ldso in ("/lib64/ld-linux-x86-64.so.2", "/lib/ld-linux-x86-64.so.2"):
        if os.access(ldso, os.X_OK):
            try:
                out = subprocess.run([ldso, "--help"], capture_output=True, text=True, timeout=10).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            if "x86-64-v3 (supported" in out:
                return "x86-64-v3"
            return "x86-64"
    return "x86-64"


def detect(root: Path = Path("/")) -> Hardware:
    return Hardware(
        threads=detect_threads(root),
        ram_mib=detect_ram_mib(root),
        cpu_vendor=detect_cpu_vendor(root),
        video_cards=detect_video_cards(root),
        binhost_level=detect_binhost_level(),
        uefi=(root / "sys/firmware/efi").is_dir(),
        arch=os.uname().machine,
    )

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .hardware import Hardware
from .runner import Runner
from .state import State

MNT = Path("/mnt/gentoo")
MAPPER_NAME = "root"            # LUKS mapping holding Btrfs (encrypted layout)
LVM_CRYPT_NAME = "cryptlvm"     # LUKS mapping holding the LVM volume group
VG_NAME = "ugi"
BTRFS_OPTS = "compress=zstd:3,noatime"


@dataclass
class Context:
    cfg: Config
    hw: Hardware
    run: Runner
    state: State
    mnt: Path = MNT
    dry_run: bool = False
    assume_yes: bool = False
    efi_part: str = ""
    root_part: str = ""   # second partition: LUKS container or (unencrypted) Btrfs
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def init(self):
        from .initsys import get
        return get(self.cfg.system.init)

    @property
    def disk(self) -> str:
        return self.cfg.disk.device

    @property
    def selinux(self) -> bool:
        """The Hardened level: SELinux (targeted policy) instead of AppArmor."""
        return self.cfg.security.hardening == "hardened"

    @property
    def stage3_flavor(self) -> str:
        return "hardened-selinux-openrc" if self.selinux else self.init.stage3_flavor

    @property
    def layout(self) -> str:
        return self.cfg.disk.layout

    @property
    def encrypted(self) -> bool:
        return self.layout != "unencrypted"

    @property
    def lvm(self) -> bool:
        return self.layout == "encrypted-lvm"

    @property
    def crypt_name(self) -> str:
        """Name of the opened LUKS mapping (/dev/mapper/<name>)."""
        return LVM_CRYPT_NAME if self.lvm else MAPPER_NAME

    @property
    def root_dev(self) -> str:
        """The device holding the Btrfs filesystem."""
        if self.lvm:
            return f"/dev/mapper/{VG_NAME}-root"
        if self.encrypted:
            return f"/dev/mapper/{MAPPER_NAME}"
        return self.root_part

    @property
    def swap_dev(self) -> str:
        return f"/dev/mapper/{VG_NAME}-swap"

    def swap_gib(self) -> int:
        """Swap volume size: as configured, or the RAM size rounded up (enough to hibernate)."""
        return self.cfg.disk.swap_gib or max(1, -(-self.hw.ram_mib // 1024))

    def target(self, path: str) -> Path:
        """Host path of a file inside the new system, e.g. target('/etc/fstab')."""
        return self.mnt / path.lstrip("/")

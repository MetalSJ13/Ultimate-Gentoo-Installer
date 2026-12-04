from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .hardware import Hardware
from .runner import Runner
from .state import State

MNT = Path("/mnt/gentoo")
MAPPER_NAME = "root"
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
    crypt_part: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def init(self):
        from .initsys import get
        return get(self.cfg.system.init)

    @property
    def disk(self) -> str:
        return self.cfg.disk.device

    @property
    def mapper(self) -> str:
        return f"/dev/mapper/{MAPPER_NAME}"

    def target(self, path: str) -> Path:
        """Host path of a file inside the new system, e.g. target('/etc/fstab')."""
        return self.mnt / path.lstrip("/")

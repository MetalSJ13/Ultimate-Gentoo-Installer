"""Progress tracking. Completed steps are recorded on the target disk, so an
install can be resumed after a failure or a reboot."""

from __future__ import annotations

from pathlib import Path

STATE_REL = "var/lib/ugi/state"


class State:
    def __init__(self, mnt: Path, dry_run: bool = False):
        self.dir = mnt / STATE_REL
        self.dry_run = dry_run
        self._memory: set[str] = set()

    def done(self, name: str) -> bool:
        if self.dry_run:
            return name in self._memory
        return (self.dir / name).exists()

    def mark(self, name: str) -> None:
        if self.dry_run:
            self._memory.add(name)
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).touch()

    def completed(self) -> list[str]:
        if self.dry_run:
            return sorted(self._memory)
        return sorted(p.name for p in self.dir.iterdir()) if self.dir.is_dir() else []

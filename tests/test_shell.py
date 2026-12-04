"""Runs the shell-level tests in tests/shell/. They mount things (bind mounts,
tmpfs, overlayfs), so they only run as root and are skipped otherwise."""

import os
import subprocess
import unittest
from pathlib import Path

SHELL_DIR = Path(__file__).parent / "shell"


def can_mount() -> bool:
    if os.geteuid() != 0:
        return False
    probe = subprocess.run(["sh", "-c", "d=$(mktemp -d) && mount -t tmpfs t $d && umount $d; rc=$?; rmdir $d; exit $rc"],
                           capture_output=True)
    return probe.returncode == 0


@unittest.skipUnless(can_mount(), "needs root and permission to mount")
class ShellTests(unittest.TestCase):
    def run_script(self, name):
        result = subprocess.run(["bash", str(SHELL_DIR / name)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("FAIL", result.stdout)

    def test_snapshot_overlay_hook(self):
        self.run_script("test_snapshot_overlay.sh")

    def test_rollback_tool(self):
        self.run_script("test_rollback.sh")


if __name__ == "__main__":
    unittest.main()

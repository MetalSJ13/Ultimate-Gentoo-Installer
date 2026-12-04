#!/bin/bash
# Ultimate Gentoo Installer - dracut module "ugi-snapshot-overlay"
#
# When the system is booted from a Snapper snapshot (GRUB > Gentoo snapshots),
# the root filesystem is a read-only Btrfs snapshot and OpenRC fails wherever it
# needs to write. This module puts a temporary RAM overlay on top of the
# snapshot so it boots normally. Changes are lost at reboot; use ugi-rollback
# to make a snapshot permanent.

check() {
    return 0
}

depends() {
    echo base
}

installkernel() {
    hostonly='' instmods overlay
}

install() {
    inst_multiple mkdir mount mountpoint
    inst_hook pre-pivot 10 "$moddir/ugi-snapshot-overlay.sh"
}

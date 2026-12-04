#!/bin/sh
# Exercise the dracut hook with real mounts. Run as root.
# Every case runs under a *shared* parent mount, like a systemd initramfs or a
# GitHub Actions runner, where `mount --move` is refused.
HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/../../ugi/data/dracut-snapshot-overlay/ugi-snapshot-overlay.sh"
fail=0
setup() {
    # SRC stands in for the snapshot's data; it lives outside the shared mount so
    # mount propagation can't make it show the overlay.
    SRC=$(mktemp -d); mkdir -p "$SRC/etc"; echo original > "$SRC/etc/hostname"
    T=$(mktemp -d)
    mount -t tmpfs ugi-test "$T" && mount --make-shared "$T"
    mkdir -p "$T/newroot"
    mount --bind "$SRC" "$T/newroot" && mount -o remount,bind,ro "$T/newroot"
    # Like a real snapshot root, the root mount itself does not propagate back to
    # its source (a bind of a shared mount would); its parent stays shared.
    mount --make-private "$T/newroot"
    export NEWROOT="$T/newroot" UGI_OVERLAY_DIR="$T/ovl"
}
teardown() { umount -R "$T" 2>/dev/null || umount -Rl "$T"; rmdir "$T"; rm -rf "$SRC"; }
run_hook() {  # $1 = rootflags
    ( FLAGS="$1"; getarg() { echo "$FLAGS"; }; info() { echo "    info: $*"; }; warn() { echo "    warn: $*"; }
      . "$HOOK" )
}
check() { if eval "$2"; then echo "  ok   $1"; else echo "  FAIL $1"; fail=1; fi; }

echo "1) snapshot boot"
setup
run_hook "subvol=@snapshots/3/snapshot,compress=zstd:3"
check "root is now an overlay"           '[ "$(findmnt -no FSTYPE "$NEWROOT" | tail -n1)" = overlay ]'
check "root is writable"                 'echo changed > "$NEWROOT/etc/hostname"'
check "writes visible in root"           'grep -q changed "$NEWROOT/etc/hostname"'
check "snapshot itself unchanged"        'grep -q original "$SRC/etc/hostname"'
check "marker file written"              'grep -q "@snapshots/3/snapshot" "$NEWROOT/etc/ugi-snapshot-boot"'
teardown

echo "2) normal boot (subvol=@)"
setup
run_hook "subvol=@,compress=zstd:3"
check "root untouched (still ro bind)"   '[ "$(findmnt -no FSTYPE "$NEWROOT" | tail -n1)" != overlay ] && ! touch "$NEWROOT/x" 2>/dev/null'
check "no overlay dir created"           '[ ! -d "$T/ovl" ]'
teardown

echo "3) overlay mount fails -> boots read-only, nothing left mounted"
setup
( FLAGS="subvol=@snapshots/5/snapshot"; getarg() { echo "$FLAGS"; }; info() { :; }; warn() { echo "    warn: $*"; }
  mount() { case "$*" in *"-t overlay"*) return 1 ;; *) command mount "$@" ;; esac; }
  . "$HOOK" )
check "root still the original snapshot" 'grep -q original "$NEWROOT/etc/hostname" && [ "$(findmnt -no FSTYPE "$NEWROOT" | tail -n1)" != overlay ]'
check "RAM layer unmounted again"        '! mountpoint -q "$T/ovl"'
teardown
exit $fail

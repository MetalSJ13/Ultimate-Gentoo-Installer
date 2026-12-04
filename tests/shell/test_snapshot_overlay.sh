#!/bin/sh
# Exercise the dracut hook with real mounts. Run as root.
HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/../../ugi/data/dracut-snapshot-overlay/ugi-snapshot-overlay.sh"
fail=0
setup() {
    T=$(mktemp -d); mkdir -p "$T/src/etc" "$T/newroot"
    echo original > "$T/src/etc/hostname"
    mount --bind "$T/src" "$T/newroot" && mount -o remount,bind,ro "$T/newroot"
    export NEWROOT="$T/newroot" UGI_OVERLAY_DIR="$T/ovl"
}
teardown() { umount -R "$T/newroot" 2>/dev/null; umount -R "$T/ovl/ram" "$T/ovl/lower" 2>/dev/null; umount -R "$T/newroot" 2>/dev/null; }
run_hook() {  # $1 = rootflags
    ( getarg() { echo "$1"; }; info() { echo "info: $*"; }; warn() { echo "warn: $*"; }
      FLAGS="$1"; getarg() { echo "$FLAGS"; }; . "$HOOK" )
}
check() { if eval "$2"; then echo "  ok   $1"; else echo "  FAIL $1"; fail=1; fi; }

echo "1) snapshot boot"
setup
run_hook "subvol=@snapshots/3/snapshot,compress=zstd:3"
check "root is now an overlay"           '[ "$(findmnt -no FSTYPE "$NEWROOT")" = overlay ]'
check "root is writable"                 'echo changed > "$NEWROOT/etc/hostname"'
check "writes visible in root"           'grep -q changed "$NEWROOT/etc/hostname"'
check "snapshot itself unchanged"        'grep -q original "$T/src/etc/hostname"'
check "marker file written"              'grep -q "@snapshots/3/snapshot" "$NEWROOT/etc/ugi-snapshot-boot"'
teardown

echo "2) normal boot (subvol=@)"
setup
run_hook "subvol=@,compress=zstd:3"
check "root untouched (still ro bind)"   '[ "$(findmnt -no FSTYPE "$NEWROOT")" != overlay ] && ! touch "$NEWROOT/x" 2>/dev/null'
check "no overlay dir created"           '[ ! -d "$T/ovl" ]'
teardown

echo "3) overlay mount fails -> root restored"
setup
( FLAGS="subvol=@snapshots/5/snapshot"; getarg() { echo "$FLAGS"; }; info() { :; }; warn() { echo "    warn: $*"; }
  mount() { case "$*" in *"-t overlay"*) return 1 ;; *) command mount "$@" ;; esac; }
  . "$HOOK" )
check "root mounted again at NEWROOT"    'mountpoint -q "$NEWROOT" && grep -q original "$NEWROOT/etc/hostname"'
teardown
exit $fail

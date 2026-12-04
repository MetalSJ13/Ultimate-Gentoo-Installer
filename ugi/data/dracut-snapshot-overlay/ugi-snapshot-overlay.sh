#!/bin/sh
# Ultimate Gentoo Installer: RAM overlay over a read-only snapshot root.
# Sourced by dracut in the pre-pivot hook; $NEWROOT is the mounted root.

type getarg >/dev/null 2>&1 || . /lib/dracut-lib.sh

ugi_flags="$(getarg rootflags=)"
case "$ugi_flags" in
    *subvol=@snapshots/*|*subvol=/@snapshots/*|*subvol=.snapshots/*|*subvol=/.snapshots/*)
        ugi_dir="${UGI_OVERLAY_DIR:-/ugi-snapshot-overlay}"
        mkdir -p "$ugi_dir/lower" "$ugi_dir/ram"
        if mount --move "$NEWROOT" "$ugi_dir/lower" \
            && mount -t tmpfs -o mode=0755,size=50% ugi-overlay "$ugi_dir/ram" \
            && mkdir -p "$ugi_dir/ram/upper" "$ugi_dir/ram/work" \
            && mount -t overlay \
                -o "lowerdir=$ugi_dir/lower,upperdir=$ugi_dir/ram/upper,workdir=$ugi_dir/ram/work" \
                ugi-snapshot "$NEWROOT"; then
            info "ugi: booted a read-only snapshot; changes go to RAM and are lost at reboot"
            echo "Booted snapshot ${ugi_flags#*subvol=} with a temporary RAM overlay." > "$NEWROOT/etc/ugi-snapshot-boot" 2>/dev/null
        else
            warn "ugi: could not set up the snapshot overlay; continuing read-only"
            mountpoint -q "$NEWROOT" 2>/dev/null || mount --move "$ugi_dir/lower" "$NEWROOT"
        fi
        ;;
esac
unset ugi_flags ugi_dir

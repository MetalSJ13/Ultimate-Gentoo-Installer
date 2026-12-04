#!/bin/sh
# Ultimate Gentoo Installer: RAM overlay over a read-only snapshot root.
# Sourced by dracut in the pre-pivot hook; $NEWROOT is the mounted root.
#
# The overlay is mounted on top of $NEWROOT, using $NEWROOT itself as the
# read-only lower layer. This needs no `mount --move`, which the kernel refuses
# under shared mounts (as set up by systemd-based initramfs images).

type getarg >/dev/null 2>&1 || . /lib/dracut-lib.sh

ugi_flags="$(getarg rootflags=)"
case "$ugi_flags" in
    *subvol=@snapshots/*|*subvol=/@snapshots/*|*subvol=.snapshots/*|*subvol=/.snapshots/*)
        ugi_dir="${UGI_OVERLAY_DIR:-/ugi-snapshot-overlay}"
        mkdir -p "$ugi_dir"
        if mount -t tmpfs -o mode=0755,size=50% ugi-overlay "$ugi_dir" \
            && mkdir -p "$ugi_dir/upper" "$ugi_dir/work" \
            && mount -t overlay \
                -o "lowerdir=$NEWROOT,upperdir=$ugi_dir/upper,workdir=$ugi_dir/work" \
                ugi-snapshot "$NEWROOT"; then
            info "ugi: booted a read-only snapshot; changes go to RAM and are lost at reboot"
            echo "Booted snapshot ${ugi_flags#*subvol=} with a temporary RAM overlay." > "$NEWROOT/etc/ugi-snapshot-boot" 2>/dev/null
        else
            warn "ugi: could not set up the snapshot overlay; continuing read-only"
            umount "$ugi_dir" 2>/dev/null
        fi
        ;;
esac
unset ugi_flags ugi_dir

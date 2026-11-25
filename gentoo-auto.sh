#!/bin/bash
# ==============================================================================
# Ultimate Gentoo Installer - host stage (runs on the live ISO)
#
# Phase 0 "stabilize" version. Usage:
#   ./gentoo-auto.sh [-c ugi.conf] /dev/sdX
#
# Re-running the script on the same disk offers to RESUME: it unlocks the
# existing LUKS container, re-mounts everything and continues from the last
# completed step (state is stored on the target disk, so it survives reboots).
# ==============================================================================

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ------------------------------------------------------------------------------
# Arguments & configuration
# ------------------------------------------------------------------------------
usage() {
    echo "Usage: $0 [-c config-file] /dev/<disk>"
    echo "  -c FILE   configuration file (default: ./ugi.conf if present)"
    exit 1
}

CONFIG_FILE=""
while getopts ":c:h" opt; do
    case "$opt" in
        c) CONFIG_FILE="$OPTARG" ;;
        *) usage ;;
    esac
done
shift $((OPTIND - 1))
[[ $# -eq 1 ]] || usage
TARGET_DISK="$1"

if [[ -z "$CONFIG_FILE" && -f "$SCRIPT_DIR/ugi.conf" ]]; then
    CONFIG_FILE="$SCRIPT_DIR/ugi.conf"
fi
if [[ -n "$CONFIG_FILE" ]]; then
    [[ -f "$CONFIG_FILE" ]] || { echo "Config file not found: $CONFIG_FILE"; exit 1; }
    # shellcheck source=/dev/null
    source "$CONFIG_FILE"
fi

# Defaults (override in ugi.conf)
: "${UGI_TIMEZONE:=America/New_York}"
: "${UGI_LOCALE:=en_US.UTF-8}"
: "${UGI_KEYMAP:=us}"
: "${UGI_HOSTNAME:=gentoo}"
: "${UGI_USER:=}"                   # prompted for if empty
: "${UGI_BUILD:=hybrid}"            # hybrid | source
: "${UGI_HARDENING:=baseline}"      # baseline | hardened
: "${UGI_LUKS_DISCARD:=no}"         # yes = pass TRIM through LUKS (faster SSD, leaks used-block map)
: "${UGI_ESP_SIZE_MIB:=1024}"
: "${UGI_LIBVIRT_SUBVOL:=yes}"      # separate no-CoW subvolume for VM images

MNT="/mnt/gentoo"
MAPPER_NAME="root"
MAPPER="/dev/mapper/${MAPPER_NAME}"
STAGE3_BASE="https://distfiles.gentoo.org/releases/amd64/autobuilds/current-stage3-amd64-desktop-openrc"
STAGE3_INDEX="latest-stage3-amd64-desktop-openrc.txt"
BINHOST_BASE="https://distfiles.gentoo.org/releases/amd64/binpackages/23.0"
GENTOO_KEY="/usr/share/openpgp-keys/gentoo-release.asc"
BTRFS_OPTS="compress=zstd:3,noatime"
LOG_FILE="/tmp/ugi-install.log"
STATE_DIR_REL="var/lib/ugi/state"

# ------------------------------------------------------------------------------
# Logging & error handling
# ------------------------------------------------------------------------------
exec > >(tee -a "$LOG_FILE") 2>&1

log()  { echo "[$(date '+%F %T')] [INFO]  $*"; }
warn() { echo "[$(date '+%F %T')] [WARN]  $*"; }
die()  { echo "[$(date '+%F %T')] [ERROR] $*"; exit 1; }

save_log() {
    if mountpoint -q "$MNT" 2>/dev/null && [[ -d "$MNT/var/log" ]]; then
        mkdir -p "$MNT/var/log/ugi"
        cp -f "$LOG_FILE" "$MNT/var/log/ugi/install.log" 2>/dev/null || true
    fi
}

on_error() {
    local line="$1" cmd="$2" code="$3"
    echo
    echo "[ERROR] Command failed (exit $code) at line $line:"
    echo "        $cmd"
    echo "[ERROR] Full log: $LOG_FILE"
    echo "[ERROR] Fix the problem and re-run this script; it will offer to resume."
    save_log
}
trap 'on_error "$LINENO" "$BASH_COMMAND" "$?"' ERR

confirm() {
    local prompt="$1" answer
    read -rp "$prompt (yes/no): " answer
    [[ "$answer" == "yes" ]]
}

# ------------------------------------------------------------------------------
# Step runner (state lives on the target disk once it is mounted)
# ------------------------------------------------------------------------------
state_dir() { echo "$MNT/$STATE_DIR_REL"; }
step_done() { [[ -f "$(state_dir)/$1" ]]; }
mark_done() { mkdir -p "$(state_dir)"; touch "$(state_dir)/$1"; }

run_step() {
    local name="$1"; shift
    if step_done "$name"; then
        log "Skipping '$name' (already completed)"
        return 0
    fi
    log "===== Step: $name ====="
    "$@"
    mark_done "$name"
    save_log
}

# ------------------------------------------------------------------------------
# Preflight checks
# ------------------------------------------------------------------------------
preflight() {
    log "===== Preflight checks ====="
    [[ $EUID -eq 0 ]] || die "Must be run as root."
    [[ -d /sys/firmware/efi ]] || die "System is not booted in UEFI mode. Only UEFI is supported."
    [[ "$(uname -m)" == "x86_64" ]] || die "Only x86_64 is supported."
    [[ -b "$TARGET_DISK" ]] || die "$TARGET_DISK is not a block device."
    [[ "$(lsblk -dno TYPE "$TARGET_DISK")" == "disk" ]] || die "$TARGET_DISK is not a whole disk (pass e.g. /dev/sda, not /dev/sda1)."

    # Refuse the disk the live system is running from
    local live_src
    for live_src in /run/initramfs/live /mnt/cdrom /run/archiso/bootmnt; do
        if mountpoint -q "$live_src" 2>/dev/null; then
            local src_dev
            src_dev="$(findmnt -no SOURCE "$live_src" || true)"
            if [[ -n "$src_dev" ]] && [[ "/dev/$(lsblk -no PKNAME "$src_dev" 2>/dev/null | head -n1)" == "$TARGET_DISK" ]]; then
                die "$TARGET_DISK holds the live installation medium."
            fi
        fi
    done

    local size_gib
    size_gib=$(( $(lsblk -bdno SIZE "$TARGET_DISK") / 1024 / 1024 / 1024 ))
    (( size_gib >= 40 )) || die "$TARGET_DISK is ${size_gib} GiB; at least 40 GiB is required."

    local tool
    for tool in parted wipefs mkfs.vfat mkfs.btrfs btrfs cryptsetup curl gpg tar xz partprobe udevadm blkid; do
        command -v "$tool" >/dev/null || die "Required tool '$tool' not found on the live system."
    done
    [[ -f "$GENTOO_KEY" ]] || die "Gentoo release key not found at $GENTOO_KEY. Use official Gentoo install media."

    log "Checking network connectivity (HTTPS)..."
    curl -fsS --max-time 15 -o /dev/null "https://distfiles.gentoo.org/" \
        || die "Cannot reach distfiles.gentoo.org over HTTPS. Configure networking first."

    log "Syncing clock (needed for GPG and TLS)..."
    if command -v chronyd >/dev/null; then
        chronyd -q 'pool pool.ntp.org iburst' >/dev/null 2>&1 || warn "chronyd time sync failed; continuing."
    elif command -v ntpd >/dev/null; then
        ntpd -gq >/dev/null 2>&1 || warn "ntpd time sync failed; continuing."
    else
        warn "No NTP client found; make sure the system clock is correct: $(date)"
    fi

    log "Preflight OK: $TARGET_DISK (${size_gib} GiB), $(nproc) threads, $(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1024 / 1024 )) GiB RAM"
}

# ------------------------------------------------------------------------------
# Partition discovery (works for sdX, nvmeXnY, mmcblkX, loopX, ...)
# ------------------------------------------------------------------------------
discover_partitions() {
    partprobe "$TARGET_DISK" 2>/dev/null || true
    udevadm settle
    local -a parts
    mapfile -t parts < <(lsblk -lnpo NAME,TYPE "$TARGET_DISK" | awk '$2=="part"{print $1}')
    [[ ${#parts[@]} -ge 2 ]] || return 1
    EFI_PART="${parts[0]}"
    CRYPT_PART="${parts[1]}"
}

# ------------------------------------------------------------------------------
# Disk setup (fresh install)
# ------------------------------------------------------------------------------
partition_disk() {
    echo
    lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINTS "$TARGET_DISK"
    echo
    warn "ALL DATA ON $TARGET_DISK WILL BE DESTROYED."
    confirm "Wipe $TARGET_DISK and install Gentoo?" || die "Aborted by user."

    if lsblk -lnpo MOUNTPOINTS "$TARGET_DISK" | grep -q '/'; then
        die "A partition on $TARGET_DISK is mounted. Unmount it first."
    fi

    log "Wiping signatures..."
    wipefs -af "$TARGET_DISK"

    log "Creating GPT: ${UGI_ESP_SIZE_MIB} MiB ESP + LUKS root"
    parted -s "$TARGET_DISK" mklabel gpt
    parted -s "$TARGET_DISK" mkpart UGI_ESP fat32 1MiB "$((UGI_ESP_SIZE_MIB + 1))MiB"
    parted -s "$TARGET_DISK" set 1 esp on
    parted -s "$TARGET_DISK" mkpart UGI_ROOT "$((UGI_ESP_SIZE_MIB + 1))MiB" 100%

    discover_partitions || die "Could not find the new partitions on $TARGET_DISK."
    log "ESP: $EFI_PART  LUKS: $CRYPT_PART"

    mkfs.vfat -F 32 -n UGI_ESP "$EFI_PART"
}

setup_luks() {
    log "Creating LUKS2 container on $CRYPT_PART (argon2id). You will be asked for a passphrase."
    modprobe dm-crypt 2>/dev/null || true
    cryptsetup luksFormat --type luks2 --cipher aes-xts-plain64 --key-size 512 \
        --hash sha512 --pbkdf argon2id --iter-time 2000 --label UGI_LUKS "$CRYPT_PART"
    open_luks
    if [[ "$UGI_LUKS_DISCARD" == "yes" ]]; then
        log "Enabling persistent discard (TRIM) passthrough"
        cryptsetup refresh --allow-discards --persistent "$MAPPER_NAME"
    fi
}

open_luks() {
    if [[ -b "$MAPPER" ]]; then
        log "LUKS container already open"
        return 0
    fi
    log "Unlocking $CRYPT_PART"
    cryptsetup open "$CRYPT_PART" "$MAPPER_NAME"
}

setup_btrfs() {
    log "Creating Btrfs filesystem and subvolumes"
    mkfs.btrfs -f -L UGI_ROOT "$MAPPER"

    local tmp
    tmp="$(mktemp -d)"
    mount "$MAPPER" "$tmp"
    local sv
    for sv in @ @home @snapshots @var_log @var_cache @distfiles; do
        btrfs subvolume create "$tmp/$sv"
    done
    [[ "$UGI_LIBVIRT_SUBVOL" == "yes" ]] && btrfs subvolume create "$tmp/@libvirt"
    umount "$tmp"
    rmdir "$tmp"
}

# ------------------------------------------------------------------------------
# Mounting (an "ensure" step: runs on every invocation, idempotent)
# ------------------------------------------------------------------------------
mount_subvol() {
    local subvol="$1" target="$2"
    mkdir -p "$target"
    if ! mountpoint -q "$target"; then
        mount -o "subvol=${subvol},${BTRFS_OPTS}" "$MAPPER" "$target"
    fi
}

subvol_exists() {
    btrfs subvolume list "$MNT" 2>/dev/null | awk '{print $NF}' | grep -qx "$1"
}

mount_filesystems() {
    log "Mounting filesystems"
    mount_subvol @ "$MNT"
    mount_subvol @home "$MNT/home"
    mount_subvol @var_log "$MNT/var/log"
    mount_subvol @var_cache "$MNT/var/cache"
    mount_subvol @distfiles "$MNT/var/cache/distfiles"
    if subvol_exists @libvirt; then
        mount_subvol @libvirt "$MNT/var/lib/libvirt/images"
    fi
    # @snapshots is mounted by the chroot stage after snapper creates its config,
    # and through fstab after that.
    if [[ -f "$MNT/etc/snapper/configs/root" ]]; then
        mount_subvol @snapshots "$MNT/.snapshots"
    fi

    mkdir -p "$MNT/boot"
    if ! mountpoint -q "$MNT/boot"; then
        mount "$EFI_PART" "$MNT/boot"
    fi
}

# ------------------------------------------------------------------------------
# Stage3
# ------------------------------------------------------------------------------
install_stage3() {
    local work
    work="$(mktemp -d)"
    export GNUPGHOME="$work/gnupg"
    mkdir -m 700 "$GNUPGHOME"
    gpg --batch --quiet --import "$GENTOO_KEY"

    log "Resolving latest stage3"
    curl -fsSL -o "$work/index.txt" "$STAGE3_BASE/$STAGE3_INDEX"
    gpg --batch --verify "$work/index.txt" 2>/dev/null \
        || die "Signature check of the stage3 index failed."
    local file
    file="$(grep -Eo 'stage3-amd64-desktop-openrc-[0-9TZ]+\.tar\.xz' "$work/index.txt" | head -n1)"
    [[ -n "$file" ]] || die "Could not determine the latest stage3 file name."

    log "Downloading $file"
    curl -fSL --retry 3 -o "$work/$file" "$STAGE3_BASE/$file"
    curl -fsSL --retry 3 -o "$work/$file.asc" "$STAGE3_BASE/$file.asc"

    log "Verifying GPG signature"
    gpg --batch --verify "$work/$file.asc" "$work/$file" \
        || die "GPG verification of $file FAILED. Do not continue."

    log "Extracting stage3 into $MNT"
    tar xpf "$work/$file" --xattrs-include='*.*' --numeric-owner -C "$MNT"

    rm -rf "$work"
    unset GNUPGHOME
}

# ------------------------------------------------------------------------------
# Hardware detection (host side; results are passed into the chroot)
# ------------------------------------------------------------------------------
detect_video_cards() {
    # Match display-class PCI devices (0x0300 VGA, 0x0302 3D, 0x0380 other) by vendor ID.
    local cards=() dev class vendor
    for dev in /sys/bus/pci/devices/*; do
        [[ -r "$dev/class" ]] || continue
        class="$(cat "$dev/class")"
        [[ "$class" == 0x0300* || "$class" == 0x0302* || "$class" == 0x0380* ]] || continue
        vendor="$(cat "$dev/vendor")"
        case "$vendor" in
            0x8086) cards+=("intel") ;;
            0x1002) cards+=("amdgpu" "radeonsi") ;;
            0x10de) cards+=("nvidia") ;;
            0x1af4) cards+=("virgl") ;;      # virtio-gpu (QEMU/KVM)
            0x1b36) cards+=("qxl") ;;        # QXL (QEMU/SPICE)
            0x15ad) cards+=("vmware") ;;     # VMware SVGA
            *) warn "Unknown display device vendor $vendor at $dev" ;;
        esac
    done
    # de-duplicate, keep order
    printf '%s\n' "${cards[@]}" | awk 'NF && !seen[$0]++' | paste -sd' ' -
}

detect_cpu_vendor() {
    if grep -q 'GenuineIntel' /proc/cpuinfo; then echo intel
    elif grep -q 'AuthenticAMD' /proc/cpuinfo; then echo amd
    else echo unknown
    fi
}

detect_binhost_level() {
    # Use x86-64-v3 binary packages if the CPU supports that level.
    local ldso
    for ldso in /lib64/ld-linux-x86-64.so.2 /lib/ld-linux-x86-64.so.2; do
        if [[ -x "$ldso" ]] && "$ldso" --help 2>/dev/null | grep -q 'x86-64-v3 (supported'; then
            echo "x86-64-v3"; return
        fi
    done
    echo "x86-64"
}

# ------------------------------------------------------------------------------
# Portage configuration (make.conf)
# ------------------------------------------------------------------------------
configure_portage() {
    local threads ram_gib jobs emerge_jobs
    threads="$(nproc)"
    ram_gib=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1024 / 1024 ))
    # ~2 GiB per compile job keeps big C++ builds (LLVM, Qt, browsers) from running out of memory
    jobs=$(( ram_gib / 2 ))
    (( jobs < 1 )) && jobs=1
    (( jobs > threads )) && jobs=$threads
    emerge_jobs=1
    (( threads >= 8 && ram_gib >= 16 )) && emerge_jobs=2

    local video_cards
    video_cards="$(detect_video_cards)"
    log "Detected VIDEO_CARDS: ${video_cards:-<none>}"
    log "MAKEOPTS: -j${jobs} -l${threads}  (threads=${threads}, RAM=${ram_gib} GiB)"

    local features="parallel-fetch"
    if [[ "$UGI_BUILD" == "hybrid" ]]; then
        features="$features getbinpkg binpkg-request-signature"
    fi

    cat > "$MNT/etc/portage/make.conf" <<EOF
# Generated by Ultimate Gentoo Installer
# Compiler: GCC (Gentoo default). Locally built packages are tuned for this CPU.
COMMON_FLAGS="-O2 -pipe -march=native"
CFLAGS="\${COMMON_FLAGS}"
CXXFLAGS="\${COMMON_FLAGS}"
FCFLAGS="\${COMMON_FLAGS}"
FFLAGS="\${COMMON_FLAGS}"
RUSTFLAGS="\${RUSTFLAGS} -C target-cpu=native"

# Parallelism sized from CPU threads and RAM (about 2 GiB per job)
MAKEOPTS="-j${jobs} -l${threads}"
EMERGE_DEFAULT_OPTS="--jobs=${emerge_jobs} --load-average=${threads} --with-bdeps=y"

FEATURES="${features}"
BINPKG_FORMAT="gpkg"

ACCEPT_LICENSE="-* @FREE @BINARY-REDISTRIBUTABLE"
GRUB_PLATFORMS="efi-64"
VIDEO_CARDS="${video_cards}"
INPUT_DEVICES="libinput"

USE="dist-kernel cryptsetup btrfs networkmanager apparmor"

LC_MESSAGES=C.utf8
EOF

    if [[ "$UGI_BUILD" == "hybrid" ]]; then
        local level
        level="$(detect_binhost_level)"
        log "Binary packages: official Gentoo binhost ($level)"
        mkdir -p "$MNT/etc/portage/binrepos.conf"
        cat > "$MNT/etc/portage/binrepos.conf/gentoobinhost.conf" <<EOF
# Generated by Ultimate Gentoo Installer
[gentoobinhost]
priority = 9999
sync-uri = ${BINHOST_BASE}/${level}/
EOF
    fi
}

# ------------------------------------------------------------------------------
# Chroot
# ------------------------------------------------------------------------------
prepare_chroot() {
    cp -L /etc/resolv.conf "$MNT/etc/resolv.conf"
    mountpoint -q "$MNT/proc" || mount --types proc /proc "$MNT/proc"
    mountpoint -q "$MNT/sys"  || { mount --rbind /sys "$MNT/sys"; mount --make-rslave "$MNT/sys"; }
    mountpoint -q "$MNT/dev"  || { mount --rbind /dev "$MNT/dev"; mount --make-rslave "$MNT/dev"; }
    mountpoint -q "$MNT/run"  || { mount --bind /run "$MNT/run"; mount --make-slave "$MNT/run"; }
}

write_chroot_env() {
    local efi_uuid crypt_uuid root_uuid cpu_vendor
    efi_uuid="$(blkid -s UUID -o value "$EFI_PART")"
    crypt_uuid="$(blkid -s UUID -o value "$CRYPT_PART")"
    root_uuid="$(blkid -s UUID -o value "$MAPPER")"
    cpu_vendor="$(detect_cpu_vendor)"

    mkdir -p "$MNT/root/ugi"
    install -m 0755 "$SCRIPT_DIR/chroot-setup.sh" "$MNT/root/ugi/chroot-setup.sh"
    {
        printf 'UGI_TIMEZONE=%q\n'     "$UGI_TIMEZONE"
        printf 'UGI_LOCALE=%q\n'       "$UGI_LOCALE"
        printf 'UGI_KEYMAP=%q\n'       "$UGI_KEYMAP"
        printf 'UGI_HOSTNAME=%q\n'     "$UGI_HOSTNAME"
        printf 'UGI_USER=%q\n'         "$UGI_USER"
        printf 'UGI_BUILD=%q\n'        "$UGI_BUILD"
        printf 'UGI_HARDENING=%q\n'    "$UGI_HARDENING"
        printf 'UGI_LUKS_DISCARD=%q\n' "$UGI_LUKS_DISCARD"
        printf 'EFI_UUID=%q\n'         "$efi_uuid"
        printf 'CRYPT_UUID=%q\n'       "$crypt_uuid"
        printf 'ROOT_UUID=%q\n'        "$root_uuid"
        printf 'MAPPER_NAME=%q\n'      "$MAPPER_NAME"
        printf 'CPU_VENDOR=%q\n'       "$cpu_vendor"
        printf 'BTRFS_OPTS=%q\n'       "$BTRFS_OPTS"
        printf 'STATE_DIR=%q\n'        "/$STATE_DIR_REL"
    } > "$MNT/root/ugi/env"
    chmod 600 "$MNT/root/ugi/env"
}

run_chroot_stage() {
    write_chroot_env
    log "Entering chroot"
    chroot "$MNT" /usr/bin/env -i HOME=/root TERM="${TERM:-linux}" \
        PATH=/usr/sbin:/usr/bin:/sbin:/bin \
        /bin/bash /root/ugi/chroot-setup.sh
}

cleanup_mounts() {
    log "Unmounting target"
    save_log
    sync
    umount -R "$MNT" 2>/dev/null || umount -Rl "$MNT" || true
    if [[ -b "$MAPPER" ]]; then
        cryptsetup close "$MAPPER_NAME" || warn "Could not close LUKS container"
    fi
}

# ------------------------------------------------------------------------------
# Main
# ------------------------------------------------------------------------------
main() {
    log "Ultimate Gentoo Installer (phase 0) - target: $TARGET_DISK"
    [[ -n "$CONFIG_FILE" ]] && log "Using config: $CONFIG_FILE"
    preflight

    local resume=no
    if discover_partitions && cryptsetup isLuks "$CRYPT_PART" 2>/dev/null; then
        echo
        warn "$TARGET_DISK already contains a LUKS partition ($CRYPT_PART)."
        echo "  resume - unlock it and continue a previous installation"
        echo "  wipe   - destroy everything and start over"
        local answer
        read -rp "Choice (resume/wipe): " answer
        case "$answer" in
            resume) resume=yes ;;
            wipe)   resume=no ;;
            *)      die "Aborted." ;;
        esac
    fi

    if [[ "$resume" == "yes" ]]; then
        open_luks
        mount_filesystems
        [[ -f "$MNT/$STATE_DIR_REL/install_stage3" ]] || warn "No progress found on the target; continuing from stage3."
    else
        partition_disk
        setup_luks
        setup_btrfs
        mount_filesystems
        mark_done disk_setup
    fi

    run_step install_stage3 install_stage3
    run_step configure_portage configure_portage
    prepare_chroot
    run_step chroot_stage run_chroot_stage
    cleanup_mounts

    trap - ERR
    echo
    log "Installation finished. Remove the installation medium and reboot."
    log "A copy of this log is in /var/log/ugi/install.log on the new system."
    log "Tip: pick 'Gentoo snapshots' in the GRUB menu to boot an earlier snapshot."
}

main "$@"

#!/bin/bash

set -euo pipefail
TARGET_DISK="${1:?Error: Disk device argument required! Usage: ./install.sh /dev/sdX}"

if [[ "$TARGET_DISK" =~ nvme ]]; then
    EFI_PART="${TARGET_DISK}p1"
    CRYPT_PART="${TARGET_DISK}p2"
else
    EFI_PART="${TARGET_DISK}1"
    CRYPT_PART="${TARGET_DISK}2"
fi

TIMEZONE="America/New_York"
LOCALE="en_US.UTF-8"
MNT="/mnt/gentoo"
HOSTNAME="gentoo-desktop"
LOG_FILE="./install.log"
STAGE3_BASE="https://distfiles.gentoo.org/releases/amd64/autobuilds/current-stage3-amd64-desktop-openrc"
STATE_DIR="/tmp/gentoo-install-state"
mkdir -p "$STATE_DIR"

# ==============================================================================
# SAFETY & SETUP
# ==============================================================================

# Ensure script runs as root
[[ $EUID -ne 0 ]] && { echo "❌ ERROR: Must be run as root"; exit 1; }

# Logging Setup
exec > >(tee -a "$LOG_FILE")
exec 2>&1

echo "[INFO] Starting Gentoo Install on ${TARGET_DISK}"
echo "==========================================================="

function log() {
    echo "--- $(date '+%Y-%m-%d %H:%M:%S') ---" >> "$LOG_FILE"
}


partition_disk() {
    log "=== Partitioning Disk ==="

    if lsblk -n "$TARGET_DISK" | grep -q part; then
        echo "⚠️ Existing partitions detected on ${TARGET_DISK}"
        read -rp "Wipe and repartition disk? (yes/no): " confirm
        [[ "$confirm" == "yes" ]] || {
            echo "Aborted."
            exit 0
        }
    else
        echo "⚠️ No partitions detected on ${TARGET_DISK}"
        read -rp "Create partition layout? (yes/no): " confirm
        [[ "$confirm" == "yes" ]] || {
            echo "Aborted."
            exit 0
        }
    fi

    echo "=== Wiping existing signatures ==="
    wipefs -af "$TARGET_DISK"

    echo "=== Creating GPT layout ==="

    parted -s "$TARGET_DISK" mklabel gpt
    parted -s "$TARGET_DISK" mkpart EFI fat32 1MiB 513MiB
    parted -s "$TARGET_DISK" set 1 esp on
    parted -s "$TARGET_DISK" mkpart ROOT 513MiB 100%

    partprobe "$TARGET_DISK"
    udevadm settle

    echo "=== Formatting EFI partition ==="
    mkfs.vfat -F 32 "$EFI_PART"
}

echo "=== Setting up LUKS ==="

setup_luks() {
    if cryptsetup isLuks "${CRYPT_PART}"; then
        echo "LUKS already exists, opening..."
        cryptsetup open "${CRYPT_PART}" root || true
        return
    fi
    echo "=== Setting up LUKS ==="
    modprobe dm-crypt
    cryptsetup luksFormat --type luks2 --cipher aes-xts-plain64 --key-size 512 --hash sha512 --pbkdf argon2id --iter-time 5000 "$CRYPT_PART"
    cryptsetup open "$CRYPT_PART" root
    
}

setup_btrfs() {
    echo "=== Creating Btrfs ==="
    if blkid /dev/mapper/root | grep -q btrfs; then
        echo "Btrfs already exists, skipping"
        return
    fi
    mkfs.btrfs -L rootfs /dev/mapper/root

    mount /dev/mapper/root /mnt
    btrfs subvolume create /mnt/@
    btrfs subvolume create /mnt/@/.snapshots
    btrfs subvolume create /mnt/@home
    btrfs subvolume create /mnt/@var_log
    btrfs subvolume create /mnt/@var_cache
    btrfs subvolume create /mnt/@distfiles
    btrfs subvolume create /mnt/@ccache
    btrfs subvolume create /mnt/@libvirt
    btrfs subvolume create /mnt/@portage_tmp
    umount /mnt
}

mount_filesystems() {
    echo "=== Mounting filesystems ==="

    mkdir -p "$MNT"

    if ! mountpoint -q "$MNT"; then
        mount -o subvol=@,compress=zstd:3,noatime,ssd,space_cache=v2 \
            /dev/mapper/root "$MNT"
    else
        echo "$MNT already mounted"
    fi

    mkdir -p "$MNT"/{home,efi,var/log,var/cache,var/tmp/ccache,var/tmp/portage,var/lib/libvirt/images}

    # Mount subvolumes for Btrfs
    mount -o subvol=@home,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/home"

    mount -o subvol=@var_log,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/var/log"

    mount -o subvol=@var_cache,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/var/cache"

    mkdir -p "$MNT/var/cache/distfiles"
  
    mount -o subvol=@distfiles,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/var/cache/distfiles" 
 
    mount -o subvol=@ccache,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/var/tmp/ccache"

    mount -o subvol=@portage_tmp,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/var/tmp/portage"

    mount -o subvol=@libvirt,compress=zstd:3,noatime,ssd,space_cache=v2 \
        /dev/mapper/root "$MNT/var/lib/libvirt/images"

    mount "$EFI_PART" "$MNT/efi"
   
}

echo "=== Downloading latest stage3 ==="

install_stage3() {

    echo "=== Checking network connectivity ==="

    ping -c 3 distfiles.gentoo.org >/dev/null 2>&1 || { echo "❌ Network connectivity failed"; exit 1; }

    echo "=== Downloading Stage3 ==="
      if [ -d "$MNT/etc/portage" ]; then
        echo "Stage3 already extracted, skipping"
        return
    fi
    cd "$MNT"

    LATEST_FILE=$(curl -s "${STAGE3_BASE}/latest-stage3-amd64-desktop-openrc.txt" | \
        grep -E 'stage3-amd64.*\.tar\.xz' | awk '{print $1}')

    if [ -z "$LATEST_FILE" ]; then
        echo "Failed to resolve stage3 file"
        exit 1
    fi
 
    FILE="${LATEST_FILE}"

    wget "$STAGE3_BASE/$FILE"
    wget "$STAGE3_BASE/$FILE.asc"
    wget "$STAGE3_BASE/$FILE.DIGESTS"

    echo "=== Verifying ==="
    gpg --import /usr/share/openpgp-keys/gentoo-release.asc
    gpg --verify "$FILE.asc" "$FILE" || { echo "GPG verification failed"; exit 1; }


    echo "=== Extracting ==="
    tar xpvf "$FILE" --xattrs-include='*.*' --numeric-owner
}

configure_system() {
    echo "=== Configuring system ==="

    cat <<EOF > "$MNT/etc/portage/make.conf"
CC="clang"
CXX="clang++"
AR="llvm-ar"
NM="llvm-nm"
RANLIB="llvm-ranlib"
COMMON_FLAGS="-O2 -march=native -mtune=native"
CFLAGS="\${COMMON_FLAGS}"
CXXFLAGS="\${COMMON_FLAGS}"
MAKEOPTS="-j$(nproc) -l$(nproc)"
GRUB_PLATFORMS="efi-64"
FEATURES="ccache buildpkg parallel-fetch parallel-install compressdebug splitdebug"
PKGDIR="/var/cache/binpkgs"
CCACHE_DIR="/var/tmp/ccache"
CCACHE_SIZE="50G"
CCACHE_SLOPPINESS="include_file_mtime,include_file_ctime,time_macros,file_macro,pch_defines"
CCACHE_COMPRESS="true"
CCACHE_COMPRESS_LEVEL="3"
BINPKG_COMPRESS="zstd"
BINPKG_COMPRESS_FLAGS="-6 -T0"
PORTAGE_COMPRESS="zstd"
PORTAGE_COMPRESS_FLAGS="-6 -T0"
PORTAGE_TMPDIR="/var/tmp/portage"
USE="cryptsetup btrfs dist-kernel networkmanager X wayland dbus elogind pulseaudio qt5 qt5widgets"
EOF
}

prepare_chroot() {
    cp /etc/resolv.conf "$MNT/etc/"

    mount --types proc /proc "$MNT/proc"
    mount --rbind /sys "$MNT/sys"
    mount --make-rslave "$MNT/sys"
    mount --rbind /dev "$MNT/dev"
    mount --make-rslave "$MNT/dev"
}

enter_chroot() {
    if [ -f "$MNT/.chroot_done" ]; then
        echo "Chroot setup already complete"
        return
    fi
    EFI_UUID=$(blkid -s UUID -o value "$EFI_PART")
    CRYPT_UUID=$(blkid -s UUID -o value "$CRYPT_PART")
    PARAMS="crypt_root=UUID=$CRYPT_UUID root=/dev/mapper/root apparmor=1 security=apparmor lsm=landlock,bpf,apparmor"
    DEFAULT_FLAGS="quiet slab_nomerge init_on_alloc=1 init_on_free=1 page_alloc.shuffle=1 pti=on randomize_kstack_offset=on vsyscall=none"

    chroot "$MNT" /bin/bash <<CHROOT
set -euxo pipefail
TIMEZONE="$TIMEZONE"
LOCALE="$LOCALE"
HOSTNAME="$HOSTNAME"
PARAMS="$PARAMS"
DEFAULT_FLAGS="$DEFAULT_FLAGS"


echo "=== SYSTEM SETUP: Portage Sync ==="
emerge-webrsync


echo "=== SYSTEM SETUP: Portage Configuration ==="


echo "--- Cache directory ---"
mkdir -p /var/cache/binpkgs
chattr +C /var/cache/binpkgs
chattr +C /var/tmp/portage
chattr +C /var/tmp/ccache
chattr +C /var/lib/libvirt/images

echo "--- CPU flags ---"
emerge --oneshot app-portage/cpuid2cpuflags
echo "*/* $(cpuid2cpuflags)" > /etc/portage/package.use/00cpu-flags

echo "--- installkernel config ---"
cat <<EOF > /etc/portage/package.use/installkernel
sys-kernel/installkernel grub ugrd -dracut -systemd -systemd-boot
EOF

echo "--- Mirrors ---"
emerge --oneshot app-portage/mirrorselect
mirrorselect -s 5 -b10 -o  >> /etc/portage/make.conf

echo "--- Repos config ---"
mkdir -p /etc/portage/repos.conf
cp /usr/share/portage/config/repos.conf \
   /etc/portage/repos.conf/gentoo.conf

echo "--- Profile selection ---"
eselect profile set default/linux/amd64/23.0/desktop

echo "sys-kernel/linux-firmware @BINARY-REDISTRIBUTABLE" | tee -a /etc/portage/package.license
# =========================


echo "=== PACKAGE INSTALL: Core System ==="
emerge sys-kernel/installkernel sys-fs/cryptsetup \
       sys-fs/btrfs-progs sys-boot/grub linux-firmware \
       app-eselect/eselect-repository app-portage/gentoolkit

echo "--- CPU microcode ---"
if grep -qi intel /proc/cpuinfo; then
    echo "sys-firmware/intel-microcode intel-ucode" | tee -a /etc/portage/package.license
    emerge sys-firmware/intel-microcode
elif grep -qi amd /proc/cpuinfo; then
    emerge sys-firmware/amd-ucode
fi

echo "--- GPU drivers ---"

if lspci | grep -qi nvidia; then
    echo "NVIDIA GPU detected"
    echo 'VIDEO_CARDS="nvidia"' >> /etc/portage/make.conf

    cat <<EOF > /etc/portage/package.use/nvidia
*/* VIDEO_CARDS: -* nvidia
*/* nvidia vdpau nvenc
x11-drivers/nvidia-drivers persistenced -kernel-open
EOF

    echo "*/* dist-kernel" >> /etc/portage/package.use/00-dist-kernel

    emerge x11-drivers/nvidia-drivers || { echo "Error installing NVIDIA drivers"; exit 1; }

    rc-update add nvidia-persistenced default || true

elif lspci | grep -qi amd; then
    echo "AMD GPU Detected"
    echo 'VIDEO_CARDS="amdgpu"' >> /etc/portage/make.conf
    cat <<EOF > /etc/portage/package.use/00video
*/* VIDEO_CARDS: -* amdgpu radeonsi
EOF

elif lspci | grep -qi QXL; then
    # echo "QEMU detected. Configuring Xorg..."
    echo "*/* VIDEO_CARDS: qxl" >> /etc/portage/package.use/xorg
    echo "*/* INPUT_DEVICES: libinput" >> /etc/portage/package.use/xorg
    emerge x11-base/xorg-server
else
    echo "No video card found. Skipping."
fi

# =========================

echo "=== SYSTEM CONFIG: Locale & Time ==="

echo "--- Timezone ---"
ln -sf /usr/share/zoneinfo/$TIMEZONE /etc/localtime

echo "--- Locale ---"
echo "$LOCALE UTF-8" >> /etc/locale.gen
locale-gen

env-update
set +u
source /etc/profile
set -u

# =========================

echo "=== SYSTEM CONFIG: Filesystems ==="

echo "--- fstab ---"
cat <<EOF > /etc/fstab
/dev/mapper/root / btrfs subvol=@,compress=zstd,noatime 0 1
/dev/mapper/root /home btrfs subvol=@home,compress=zstd,noatime,nodev,nosuid 0 2
/dev/mapper/root /var/log btrfs subvol=@var_log,compress=zstd,noatime,nodev,nosuid 0 2
/dev/mapper/root /var/cache btrfs subvol=@var_cache,compress=zstd,noatime,nodev,nosuid 0 2
/dev/mapper/root /var/cache/distfiles btrfs subvol=@distfiles,compress=zstd,noatime,nodev,nosuid 0 2
/dev/mapper/root /var/tmp/ccache btrfs subvol=@ccache,compress=zstd,noatime,nodev,nosuid 0 2
/dev/mapper/root /var/lib/libvirt/images btrfs subvol=@libvirt,compress=zstd,noatime,nodev,nosuid 0 2
tmpfs /var/tmp/portage tmpfs rw,nosuid,nodev,noatime,size=27G,mode=1777 0 0
UUID=$EFI_UUID /efi vfat defaults 0 2
EOF

echo "--- crypttab ---"
echo "root UUID=$CRYPT_UUID none luks" > /etc/crypttab

# =========================

echo "=== SYSTEM CONFIG: Host Identity ==="

echo "--- Hostname ---"
echo "$HOSTNAME" > /etc/hostname

echo "--- Hosts file ---"
cat <<EOF > /etc/hosts
127.0.0.1 localhost
127.0.1.1 $HOSTNAME
EOF

# =========================

echo "=== KERNEL & BOOTLOADER ==="

echo "--- Kernel install ---"
emerge sys-kernel/gentoo-kernel-bin

echo "--- GRUB configuration ---"

if grep -q '^GRUB_CMDLINE_LINUX=' /etc/default/grub; then
    sed -i "s|^GRUB_CMDLINE_LINUX=\"|GRUB_CMDLINE_LINUX=\"${PARAMS} |" /etc/default/grub
else
    echo "GRUB_CMDLINE_LINUX=\"${PARAMS}\"" >> /etc/default/grub
fi

if grep -q '^GRUB_CMDLINE_LINUX_DEFAULT=' /etc/default/grub; then
    sed -i "s|^GRUB_CMDLINE_LINUX_DEFAULT=.*|GRUB_CMDLINE_LINUX_DEFAULT=\"${DEFAULT_FLAGS}\"|" /etc/default/grub
else
    echo "GRUB_CMDLINE_LINUX_DEFAULT=\"${DEFAULT_FLAGS}\"" >> /etc/default/grub
fi

grep -q '^GRUB_ENABLE_CRYPTODISK=y' /etc/default/grub || \
echo 'GRUB_ENABLE_CRYPTODISK=y' >> /etc/default/grub

echo "--- Installing GRUB ---"
grub-install --target=x86_64-efi --efi-directory=/efi --bootloader-id=gentoo
grub-mkconfig -o /boot/grub/grub.cfg

# =========================

echo "=== SERVICES & SECURITY ==="

echo "net-misc/networkmanager iwd -wpa_supplicant" > /etc/portage/package.use/networkmanager

echo "--- Install Required Apps and Services ---"

cat <<EOF > /etc/NetworkManager/conf.d/99-wifi-backend.conf
[main]
plugins=keyfile

[device]
wifi.backend=iwd
wifi.scan-rand-mac-address=yes

[connection]
wifi.cloned-mac-address=stable
ethernet.cloned-mac-address=stable
EOF

rc-update add NetworkManager default
rc-update add cronie default
rc-update add chronyd default
rc-update add apparmor default
rc-update add ufw default
rc-update add zram-init default


ufw default deny incoming
ufw default allow outgoing
ufw enable

cat <<EOF > /etc/conf.d/zram-init
compression="zstd"
zram_size="ram / 2"
zram_devices=1
swap_priority=100
EOF

snapper -c root create-config /
chmod 750 /.snapshots
chown :root /.snapshots
sed -i '
s/^TIMELINE_CREATE=.*/TIMELINE_CREATE="yes"/
s/^TIMELINE_CLEANUP=.*/TIMELINE_CLEANUP="yes"/
s/^NUMBER_CLEANUP=.*/NUMBER_CLEANUP="yes"/
s/^TIMELINE_LIMIT_HOURLY=.*/TIMELINE_LIMIT_HOURLY="5"/
s/^TIMELINE_LIMIT_DAILY=.*/TIMELINE_LIMIT_DAILY="7"/
s/^TIMELINE_LIMIT_WEEKLY=.*/TIMELINE_LIMIT_WEEKLY="4"/
s/^TIMELINE_LIMIT_MONTHLY=.*/TIMELINE_LIMIT_MONTHLY="3"/
s/^NUMBER_LIMIT=.*/NUMBER_LIMIT="10"/
s/^NUMBER_LIMIT_IMPORTANT=.*/NUMBER_LIMIT_IMPORTANT="5"/
s/^EMPTY_PRE_POST_CLEANUP=.*/EMPTY_PRE_POST_CLEANUP="yes"/
' /etc/snapper/configs/root

cat <<'EOF' > /etc/portage/bashrc
#!/bin/bash

SNAPPER_CONFIG="root"
PAIR_FILE="/tmp/snapper_pre_id"

if [[ "$EBUILD_PHASE" == "preinst" ]]; then
    snapper -c "$SNAPPER_CONFIG" create \
        --type pre \
        --print-number \
        --description "pre-emerge ${CATEGORY}/${PF}" \
        > "$PAIR_FILE"
fi

if [[ "$EBUILD_PHASE" == "postinst" ]]; then
    if [[ -f "$PAIR_FILE" ]]; then
        PRE_NUM=$(cat "$PAIR_FILE")
        snapper -c "$SNAPPER_CONFIG" create \
            --type post \
            --pre-number "$PRE_NUM" \
            --description "post-emerge ${CATEGORY}/${PF}"
        rm -f "$PAIR_FILE"
    fi
fi
EOF

chmod +x /etc/portage/bashrc

echo "--- Sysctl hardening ---"
cat <<EOF > /etc/sysctl.d/99-hardening.conf
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
kernel.unprivileged_bpf_disabled = 1
kernel.perf_event_paranoid = 3
net.core.bpf_jit_harden = 2
kernel.yama.ptrace_scope = 1
net.ipv4.conf.all.rp_filter = 1
net.ipv4.tcp_syncookies = 1
fs.protected_fifos = 2
fs.protected_regular = 2
fs.protected_symlinks = 1
fs.protected_hardlinks = 1
fs.suid_dumpable = 0
net.ipv4.conf.default.rp_filter = 1
vm.swappiness=180
kernel.panic = 10
kernel.panic_on_oops = 1
kernel.core_pattern = |/bin/false
EOF



echo "--- Sudo config ---"
echo "%wheel ALL=(ALL) ALL" > /etc/sudoers.d/wheel
chmod 440 /etc/sudoers.d/wheel
echo "Defaults timestamp_timeout=5" >> /etc/sudoers

echo "--- Password hashing ---"
echo "ENCRYPT_METHOD YESCRYPT" >> /etc/login.defs

# =========================

echo "=== USER SETUP ==="

echo "--- Root password ---"
passwd

echo "--- Create user ---"
useradd -m -G users,wheel,audio,video -s /bin/bash user
passwd user

# =========================

echo "=== FINAL CLEANUP ==="
emerge --depclean || true
rm -f /stage3-*.tar.*
touch /.chroot_done

CHROOT

}

cleanup_mounts() {
    echo "=== Cleaning up mounts ==="

    # Unmount in reverse order (important)
    mountpoint -q "$MNT/dev" && umount -l "$MNT/dev"
    mountpoint -q "$MNT/sys" && umount -l "$MNT/sys"
    mountpoint -q "$MNT/proc" && umount -l "$MNT/proc"

    mountpoint -q "$MNT/efi" && umount "$MNT/efi"
    mountpoint -q "$MNT/home" && umount "$MNT/home"
    mountpoint -q "$MNT/var/log" && umount "$MNT/var/log"
    mountpoint -q "$MNT/var/cache/distfiles" && umount "$MNT/var/cache/distfiles"
    mountpoint -q "$MNT/var/cache" && umount "$MNT/var/cache"
    mountpoint -q "$MNT/var/tmp/ccache" && umount "$MNT/var/tmp/ccache"
    mountpoint -q "$MNT/var/tmp/portage" && umount "$MNT/var/tmp/portage"
    mountpoint -q "$MNT/var/lib/libvirt/images" && umount "$MNT/var/lib/libvirt/images"

    mountpoint -q "$MNT" && umount "$MNT"

    # Close LUKS
    if cryptsetup status root &>/dev/null; then
        echo "=== Closing LUKS container ==="
        cryptsetup close root
    fi

    echo "=== Done cleanup ==="
}

### ===== EXECUTION ===== ##

run_step() {
    local name="$1"
    shift

    if [ -f "$STATE_DIR/.step_$name" ]; then
        echo "=== Skipping $name ==="
        return
    fi

    echo "=== Running $name ==="

    "$@"

    touch "$STATE_DIR/.step_$name"
}

run_step partition_disk partition_disk
run_step setup_luks setup_luks
run_step setup_btrfs setup_btrfs
run_step mount_filesystems mount_filesystems
run_step install_stage3 install_stage3
run_step configure_system configure_system
run_step prepare_chroot prepare_chroot
run_step enter_chroot enter_chroot
run_step cleanup_mounts cleanup_mounts
echo "=== DONE! Reboot the machine and run the post install script after logging in. ==="


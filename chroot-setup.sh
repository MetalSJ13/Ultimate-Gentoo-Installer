#!/bin/bash
# ==============================================================================
# Ultimate Gentoo Installer - chroot stage
#
# Copied into the target as /root/ugi/chroot-setup.sh and run by gentoo-auto.sh.
# Every step is checkpointed in $STATE_DIR, so a failed run can be resumed
# without redoing finished work.
# ==============================================================================

# shellcheck source=/dev/null
source /root/ugi/env
# /etc/profile is not written for `set -eu`; source it before enabling strict mode.
# shellcheck source=/dev/null
source /etc/profile 2>/dev/null || true
set -Eeuo pipefail

log()  { echo "[$(date '+%F %T')] [chroot] $*"; }
warn() { echo "[$(date '+%F %T')] [chroot] [WARN] $*"; }
die()  { echo "[$(date '+%F %T')] [chroot] [ERROR] $*"; exit 1; }

trap 'echo "[chroot] [ERROR] line $LINENO: $BASH_COMMAND (exit $?)"' ERR

mkdir -p "$STATE_DIR"
run_step() {
    local name="chroot_$1"; shift
    if [[ -f "$STATE_DIR/$name" ]]; then
        log "Skipping '$name' (already completed)"
        return 0
    fi
    log "----- $name -----"
    "$@"
    touch "$STATE_DIR/$name"
}

# Set KEY="VALUE" in a shell-style config file (replace if present, else append).
set_kv() {
    local file="$1" key="$2" value="$3"
    touch "$file"
    if grep -qE "^#?[[:space:]]*${key}=" "$file"; then
        sed -i -E "s|^#?[[:space:]]*${key}=.*|${key}=\"${value//|/\\|}\"|" "$file"
    else
        printf '%s="%s"\n' "$key" "$value" >> "$file"
    fi
}

video_cards() { portageq envvar VIDEO_CARDS 2>/dev/null || true; }

# ------------------------------------------------------------------------------
# Portage
# ------------------------------------------------------------------------------
step_sync() {
    emerge-webrsync
}

step_portage_config() {
    eselect profile set default/linux/amd64/23.0/desktop

    mkdir -p /etc/portage/package.use /etc/portage/package.license \
             /etc/portage/package.accept_keywords /etc/portage/package.env \
             /etc/portage/env /etc/portage/package.mask /etc/portage/package.unmask

    # Kernel installation: dracut initramfs (unlocks LUKS) + GRUB menu regeneration
    echo "sys-kernel/installkernel dracut grub" > /etc/portage/package.use/installkernel
    echo "net-misc/networkmanager iwd -wpa_supplicant" > /etc/portage/package.use/networkmanager

    if [[ " $(video_cards) " == *" nvidia "* ]]; then
        echo "x11-drivers/nvidia-drivers NVIDIA-r2 NVIDIA-2023" > /etc/portage/package.license/nvidia
    fi
    if [[ "$CPU_VENDOR" == "intel" ]]; then
        echo "sys-firmware/intel-microcode intel-ucode" > /etc/portage/package.license/intel-microcode
    fi

    # Build very large packages on disk instead of in a RAM-backed PORTAGE_TMPDIR
    echo 'PORTAGE_TMPDIR="/var/tmp/notmpfs"' > /etc/portage/env/notmpfs.conf
    mkdir -p /var/tmp/notmpfs
    cat > /etc/portage/package.env/notmpfs <<'EOF'
dev-lang/rust notmpfs.conf
llvm-core/llvm notmpfs.conf
llvm-core/clang notmpfs.conf
sys-devel/gcc notmpfs.conf
www-client/chromium notmpfs.conf
www-client/firefox notmpfs.conf
dev-qt/qtwebengine notmpfs.conf
app-office/libreoffice notmpfs.conf
EOF

    if [[ "$UGI_BUILD" == "hybrid" ]]; then
        log "Setting up binary package signature verification (getuto)"
        getuto
    fi

    log "Detecting CPU instruction set flags"
    emerge --oneshot --quiet-build app-portage/cpuid2cpuflags
    echo "*/* $(cpuid2cpuflags)" > /etc/portage/package.use/00cpu-flags
}

step_locale() {
    ln -sf "/usr/share/zoneinfo/${UGI_TIMEZONE}" /etc/localtime
    echo "${UGI_TIMEZONE}" > /etc/timezone

    local charset="${UGI_LOCALE##*.}"
    grep -qxF "${UGI_LOCALE} ${charset}" /etc/locale.gen || echo "${UGI_LOCALE} ${charset}" >> /etc/locale.gen
    grep -qxF "C.UTF-8 UTF-8" /etc/locale.gen || echo "C.UTF-8 UTF-8" >> /etc/locale.gen
    locale-gen

    local lname
    lname="$(eselect locale list | grep -i "${UGI_LOCALE%%.*}\.utf" | head -n1 | awk '{print $2}')"
    if [[ -n "$lname" ]]; then
        eselect locale set "$lname"
    else
        warn "Locale ${UGI_LOCALE} not found in 'eselect locale list'; leaving default."
    fi
    env-update
}

step_world() {
    log "Updating @world with the new profile and USE flags (this can take a while)"
    emerge --update --deep --newuse @world
}

step_base_packages() {
    emerge --noreplace \
        app-admin/sudo \
        app-backup/snapper \
        app-eselect/eselect-repository \
        app-portage/gentoolkit \
        app-shells/bash-completion \
        dev-vcs/git \
        net-firewall/ufw \
        net-misc/chrony \
        net-misc/networkmanager \
        net-wireless/iwd \
        sys-apps/apparmor \
        sys-apps/apparmor-utils \
        sys-apps/pciutils \
        sys-block/zram-init \
        sys-boot/efibootmgr \
        sys-boot/grub \
        sys-fs/btrfs-progs \
        sys-fs/cryptsetup \
        sys-fs/dosfstools \
        sys-fs/inotify-tools \
        sys-kernel/dracut \
        sys-kernel/installkernel \
        sys-kernel/linux-firmware \
        sys-process/cronie

    # Not critical; don't abort the install if the profile set is unavailable.
    emerge --noreplace sec-policy/apparmor-profiles \
        || warn "Could not install sec-policy/apparmor-profiles; AppArmor will have few profiles."
}

step_grub_btrfs() {
    # grub-btrfs lives in the GURU community overlay. Enable GURU but only
    # allow this one package from it.
    eselect repository enable guru
    emaint sync --repo guru
    echo "*/*::guru" > /etc/portage/package.mask/guru
    echo "app-backup/grub-btrfs::guru" > /etc/portage/package.unmask/grub-btrfs
    echo "app-backup/grub-btrfs ~amd64" > /etc/portage/package.accept_keywords/grub-btrfs
    emerge --noreplace app-backup/grub-btrfs
}

# ------------------------------------------------------------------------------
# Filesystems & boot
# ------------------------------------------------------------------------------
step_fstab() {
    local o="$BTRFS_OPTS"
    {
        echo "# Generated by Ultimate Gentoo Installer"
        echo "UUID=${ROOT_UUID}  /                     btrfs  subvol=@,${o}  0 0"
        echo "UUID=${ROOT_UUID}  /home                 btrfs  subvol=@home,${o},nodev,nosuid  0 0"
        echo "UUID=${ROOT_UUID}  /.snapshots           btrfs  subvol=@snapshots,${o},nodev,nosuid,noexec  0 0"
        echo "UUID=${ROOT_UUID}  /var/log              btrfs  subvol=@var_log,${o},nodev,nosuid,noexec  0 0"
        echo "UUID=${ROOT_UUID}  /var/cache            btrfs  subvol=@var_cache,${o},nodev,nosuid  0 0"
        echo "UUID=${ROOT_UUID}  /var/cache/distfiles  btrfs  subvol=@distfiles,${o},nodev,nosuid,noexec  0 0"
        if btrfs subvolume list / | awk '{print $NF}' | grep -qx '@libvirt'; then
            echo "UUID=${ROOT_UUID}  /var/lib/libvirt/images  btrfs  subvol=@libvirt,${o},nodev,nosuid  0 0"
        fi
        echo "UUID=${EFI_UUID}  /boot  vfat  umask=0077,noatime  0 2"
        echo "tmpfs  /var/tmp/portage  tmpfs  rw,nosuid,nodev,noatime,size=50%,mode=0775,uid=$(id -u portage),gid=$(id -g portage)  0 0"
        echo "tmpfs  /tmp  tmpfs  rw,nosuid,nodev,noatime,size=25%,mode=1777  0 0"
    } > /etc/fstab

    local opts="luks"
    [[ "$UGI_LUKS_DISCARD" == "yes" ]] && opts="luks,discard"
    echo "${MAPPER_NAME} UUID=${CRYPT_UUID} none ${opts}" > /etc/crypttab

    # No-CoW for directories full of frequently rewritten large files
    [[ -d /var/lib/libvirt/images ]] && chattr +C /var/lib/libvirt/images || true
}

step_dracut() {
    mkdir -p /etc/dracut.conf.d
    cat > /etc/dracut.conf.d/10-ugi.conf <<'EOF'
# Generated by Ultimate Gentoo Installer
hostonly="yes"
add_dracutmodules+=" crypt btrfs "
early_microcode="yes"
compress="zstd"
EOF
}

step_microcode() {
    case "$CPU_VENDOR" in
        intel) emerge --noreplace sys-firmware/intel-microcode ;;
        amd)   log "AMD microcode is provided by sys-kernel/linux-firmware (loaded early by dracut)" ;;
        *)     warn "Unknown CPU vendor; skipping microcode" ;;
    esac
}

step_grub_defaults() {
    local cmdline="rd.luks.uuid=${CRYPT_UUID} apparmor=1 lsm=landlock,lockdown,yama,integrity,apparmor,bpf"
    [[ "$UGI_LUKS_DISCARD" == "yes" ]] && cmdline="$cmdline rd.luks.allow-discards"

    local defaults="quiet slab_nomerge init_on_alloc=1 page_alloc.shuffle=1 randomize_kstack_offset=on vsyscall=none"
    [[ "$UGI_HARDENING" == "hardened" ]] && defaults="$defaults init_on_free=1"

    set_kv /etc/default/grub GRUB_DISTRIBUTOR "Gentoo"
    set_kv /etc/default/grub GRUB_CMDLINE_LINUX "$cmdline"
    set_kv /etc/default/grub GRUB_CMDLINE_LINUX_DEFAULT "$defaults"
    set_kv /etc/default/grub GRUB_TIMEOUT "5"
    # GRUB never unlocks the disk: kernels live on the unencrypted ESP (/boot).
    sed -i '/^GRUB_ENABLE_CRYPTODISK=/d' /etc/default/grub
}

step_kernel() {
    # installkernel[dracut,grub] builds the initramfs and refreshes grub.cfg
    emerge --noreplace sys-kernel/gentoo-kernel-bin
}

step_gpu() {
    local vc
    vc=" $(video_cards) "
    log "VIDEO_CARDS:${vc}"
    if [[ "$vc" == *" nvidia "* ]]; then
        # Must come after the kernel: the module is built against it.
        emerge --noreplace x11-drivers/nvidia-drivers
        [[ -x /etc/init.d/nvidia-persistenced ]] && rc-update add nvidia-persistenced default
    fi
    # Mesa / Xorg drivers for intel, amdgpu, virgl, qxl, vmware are pulled in by
    # the desktop profile via VIDEO_CARDS when a desktop environment is installed.
}

step_snapper() {
    # snapper wants to create /.snapshots itself; replace that nested subvolume
    # with the top-level @snapshots subvolume (keeps snapshots out of rollbacks).
    mountpoint -q /.snapshots && umount /.snapshots
    if [[ -e /.snapshots ]]; then
        btrfs subvolume delete /.snapshots 2>/dev/null || rmdir /.snapshots
    fi
    snapper --no-dbus -c root create-config /
    btrfs subvolume delete /.snapshots
    mkdir /.snapshots
    mount /.snapshots
    chmod 750 /.snapshots

    local cfg=/etc/snapper/configs/root
    set_kv "$cfg" ALLOW_GROUPS "wheel"
    set_kv "$cfg" TIMELINE_CREATE "yes"
    set_kv "$cfg" TIMELINE_CLEANUP "yes"
    set_kv "$cfg" NUMBER_CLEANUP "yes"
    set_kv "$cfg" NUMBER_LIMIT "10"
    set_kv "$cfg" NUMBER_LIMIT_IMPORTANT "5"
    set_kv "$cfg" TIMELINE_LIMIT_HOURLY "5"
    set_kv "$cfg" TIMELINE_LIMIT_DAILY "7"
    set_kv "$cfg" TIMELINE_LIMIT_WEEKLY "4"
    set_kv "$cfg" TIMELINE_LIMIT_MONTHLY "3"
    set_kv "$cfg" TIMELINE_LIMIT_YEARLY "0"
    set_kv "$cfg" EMPTY_PRE_POST_CLEANUP "yes"

    # One pre/post snapshot pair per emerge run (replaces the old per-package bashrc hook)
    cat > /usr/local/sbin/ugi-emerge <<'EOF'
#!/bin/bash
# Run emerge between a snapper pre/post snapshot pair and refresh the GRUB snapshot menu.
desc="emerge $*"
pre="$(snapper --no-dbus -c root create --type pre --print-number --cleanup-algorithm number --description "${desc:0:120}")"
emerge "$@"
rc=$?
snapper --no-dbus -c root create --type post --pre-number "$pre" --cleanup-algorithm number --description "${desc:0:120}"
if ! pgrep -x grub-btrfsd >/dev/null; then
    grub-mkconfig -o /boot/grub/grub.cfg >/dev/null 2>&1 || echo "warning: grub-mkconfig failed" >&2
fi
exit $rc
EOF
    chmod 755 /usr/local/sbin/ugi-emerge
}

step_bootloader() {
    local gbcfg=/etc/default/grub-btrfs/config
    if [[ -f "$gbcfg" ]]; then
        set_kv "$gbcfg" GRUB_BTRFS_SUBMENUNAME "Gentoo snapshots"
    fi

    grub-install --target=x86_64-efi --efi-directory=/boot --bootloader-id=gentoo
    # Also install to the fallback path; some firmware ignores NVRAM boot entries.
    grub-install --target=x86_64-efi --efi-directory=/boot --removable

    # A first snapshot so the snapshot menu is never empty
    snapper --no-dbus -c root create --description "Fresh install" --userdata important=yes
    grub-mkconfig -o /boot/grub/grub.cfg
}

# ------------------------------------------------------------------------------
# System configuration, services & security
# ------------------------------------------------------------------------------
step_identity() {
    echo "${UGI_HOSTNAME}" > /etc/hostname
    set_kv /etc/conf.d/hostname hostname "${UGI_HOSTNAME}"
    set_kv /etc/conf.d/keymaps keymap "${UGI_KEYMAP}"
    cat > /etc/hosts <<EOF
127.0.0.1   localhost
::1         localhost
127.0.1.1   ${UGI_HOSTNAME}
EOF
}

step_network() {
    mkdir -p /etc/NetworkManager/conf.d
    cat > /etc/NetworkManager/conf.d/99-ugi.conf <<'EOF'
[device]
wifi.backend=iwd
wifi.scan-rand-mac-address=yes

[connection]
wifi.cloned-mac-address=stable
ethernet.cloned-mac-address=stable
EOF
}

step_firewall() {
    # Configure ufw through its files only. Running `ufw enable` inside the
    # chroot would change the LIVE system's firewall, not the new one.
    set_kv /etc/default/ufw DEFAULT_INPUT_POLICY "DROP"
    set_kv /etc/default/ufw DEFAULT_OUTPUT_POLICY "ACCEPT"
    set_kv /etc/default/ufw DEFAULT_FORWARD_POLICY "DROP"
    sed -i -E 's/^ENABLED=.*/ENABLED=yes/' /etc/ufw/ufw.conf
}

step_zram() {
    # Compressed swap in RAM, half the size of physical memory.
    local half_mib
    half_mib=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1024 / 2 ))
    cat > /etc/conf.d/zram-init <<EOF
# Generated by Ultimate Gentoo Installer
load_on_start="yes"
unload_on_stop="yes"
num_devices="1"
type0="swap"
size0="${half_mib}"
algo0="zstd"
labl0="zram_swap"
EOF
}

step_sysctl() {
    cat > /etc/sysctl.d/90-ugi-baseline.conf <<'EOF'
# Ultimate Gentoo Installer - baseline hardening
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
kernel.unprivileged_bpf_disabled = 1
net.core.bpf_jit_harden = 2
kernel.perf_event_paranoid = 3
kernel.yama.ptrace_scope = 1
fs.protected_fifos = 2
fs.protected_regular = 2
fs.protected_symlinks = 1
fs.protected_hardlinks = 1
fs.suid_dumpable = 0
kernel.core_pattern = |/bin/false
net.ipv4.tcp_syncookies = 1
net.ipv4.tcp_rfc1337 = 1
net.ipv4.conf.all.rp_filter = 1
net.ipv4.conf.default.rp_filter = 1
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.default.accept_redirects = 0
net.ipv4.conf.all.secure_redirects = 0
net.ipv4.conf.default.secure_redirects = 0
net.ipv4.conf.all.send_redirects = 0
net.ipv4.conf.default.send_redirects = 0
net.ipv4.conf.all.accept_source_route = 0
net.ipv4.conf.default.accept_source_route = 0
net.ipv6.conf.all.accept_redirects = 0
net.ipv6.conf.default.accept_redirects = 0
net.ipv6.conf.all.accept_source_route = 0
net.ipv6.conf.default.accept_source_route = 0
# zram swap is cheap, so prefer it over dropping page cache
vm.swappiness = 180
EOF

    if [[ "$UGI_HARDENING" == "hardened" ]]; then
        cat > /etc/sysctl.d/91-ugi-hardened.conf <<'EOF'
# Ultimate Gentoo Installer - opt-in hardened tier
# Reboot instead of continuing after a kernel oops (can lose unsaved work)
kernel.panic_on_oops = 1
kernel.panic = 10
# Forbid replacing the running kernel via kexec
kernel.kexec_load_disabled = 1
# Disable the magic SysRq key
kernel.sysrq = 0
EOF
    fi
}

step_sudo() {
    # sudo does not always create /etc/sudoers.d, so make sure it exists and
    # that /etc/sudoers actually reads it.
    [[ -f /etc/sudoers ]] || die "/etc/sudoers is missing; app-admin/sudo did not install correctly."
    install -d -m 0750 /etc/sudoers.d
    if ! grep -qE '^[@#]includedir[[:space:]]+/etc/sudoers\.d' /etc/sudoers; then
        echo '@includedir /etc/sudoers.d' >> /etc/sudoers
    fi

    # Validate before installing, so a broken file can never lock out sudo.
    local tmp
    tmp="$(mktemp)"
    printf '%s\n' '%wheel ALL=(ALL:ALL) ALL' 'Defaults timestamp_timeout=5' > "$tmp"
    visudo -cf "$tmp"
    install -m 0440 "$tmp" /etc/sudoers.d/10-ugi
    rm -f "$tmp"
    visudo -c
}

step_services() {
    local svc runlevel
    while read -r svc runlevel; do
        if [[ -x "/etc/init.d/$svc" ]]; then
            rc-update add "$svc" "$runlevel"
        else
            warn "Service '$svc' not found; not enabled."
        fi
    done <<'EOF'
apparmor boot
zram-init boot
elogind boot
NetworkManager default
chronyd default
cronie default
ufw default
grub-btrfsd default
EOF
}

# ------------------------------------------------------------------------------
# Users
# ------------------------------------------------------------------------------
step_users() {
    echo
    log "Set the ROOT password"
    until passwd root; do warn "Password not set, try again."; done

    local user="$UGI_USER"
    until [[ "$user" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; do
        [[ -n "$user" ]] && warn "Invalid user name '$user'."
        read -rp "Name of your user account (lowercase): " user
    done

    local groups=() g
    for g in users wheel audio video input usb; do
        getent group "$g" >/dev/null && groups+=("$g")
    done
    if ! id "$user" >/dev/null 2>&1; then
        useradd -m -s /bin/bash -G "$(IFS=,; echo "${groups[*]}")" "$user"
    fi
    log "Set the password for '$user'"
    until passwd "$user"; do warn "Password not set, try again."; done
}

step_finish() {
    rm -f /stage3-*.tar.* 2>/dev/null || true
}

# ------------------------------------------------------------------------------
# Run
# ------------------------------------------------------------------------------
run_step sync            step_sync
run_step portage_config  step_portage_config
run_step locale          step_locale
run_step world           step_world
run_step base_packages   step_base_packages
run_step grub_btrfs      step_grub_btrfs
run_step fstab           step_fstab
run_step dracut          step_dracut
run_step microcode       step_microcode
run_step grub_defaults   step_grub_defaults
run_step kernel          step_kernel
run_step gpu             step_gpu
run_step snapper         step_snapper
run_step bootloader      step_bootloader
run_step identity        step_identity
run_step network         step_network
run_step firewall        step_firewall
run_step zram            step_zram
run_step sysctl          step_sysctl
run_step sudo            step_sudo
run_step services        step_services
run_step users           step_users
run_step finish          step_finish

log "Chroot stage complete."

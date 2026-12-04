# shellcheck shell=sh
# Ultimate Gentoo Installer: remind the user when running a booted snapshot.
if [ -e /etc/ugi-snapshot-boot ]; then
    echo
    echo "*** $(cat /etc/ugi-snapshot-boot)"
    echo "*** Changes are lost at reboot. To keep this snapshot as your system: sudo ugi-rollback"
    echo
fi

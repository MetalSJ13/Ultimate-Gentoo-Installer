#!/bin/bash
# Gentoo Desktop Environment Installer Script

# --- Define desktop environments ---
declare -A desktops

desktops[kde]="kde-plasma/plasma-meta kde-apps/kdecore-meta sddm kde-apps/kdemultimedia-meta kde-apps/kdeutils-meta kde-apps/okular kde-apps/gwenview kde-apps/kate"
desktops[cinnamon]="gnome-extra/cinnamon lightdm lightdm-gtk-greeter x11-terms/gnome-terminal app-text/evince media-gfx/eog app-editors/gedit gnome-extra/gnome-calculator app-arch/file-roller gui-libs/display-manager-init dev-util/gtk-update-icon-cache"
desktops[xfce]="xfce-base/xfce4-meta app-editors/mousepad x11-themes/xfwm4-themes xfce-extra/xfce4-clipman-plugin xfce-extra/xfce4-datetime-plugin xfce-extra/xfce4-places-plugin xfce-extra/xfce4-whiskermenu-plugin xfce-extra/xfce4-pulseaudio-plugin xfce-extra/xfce4-screensaver xfce-extra/xfce4-taskmanager gui-libs/display-manager-init lightdm lightdm-gtk-greeter"
desktops[lxde]="lxde-base/lxde-meta lxde-base/lxdm app-editors/leafpad gui-libs/display-manager-init"
desktops[lxqt]="lxqt-base/lxqt-meta gui-libs/display-manager-init sddm openbox x11-apps/xscreensaver"
desktops[mate]="mate-base/mate mate-extra/mate-screensaver gui-libs/display-manager-init mate-extra/caja-extensions mate-extra/mate-power-manager mate-extra/mate-utils mate-extra/mate-calc mate-media lightdm lightdm-gtk-greeter"

# --- Helper functions ---

# Function to install packages
install_packages() {
    local pkgs=("$@")
    for pkg in "${pkgs[@]}"; do
        if ! equery -q list -i "$pkg"; then
            echo "Installing $pkg..."
            emerge --jobs="$(nproc)" --ask=n --quiet "$pkg"
        else
            echo "$pkg is already installed, skipping."
        fi
    done
}

# Function to uninstall packages in bulk
uninstall_packages() {
    local pkgs=("$@")
    if [ ${#pkgs[@]} -gt 0 ]; then
        echo "The following packages will be uninstalled:"
        for pkg in "${pkgs[@]}"; do
            echo "$pkg"
        done

        read -rp "Do you want to uninstall these conflicting packages? (y/n): " uninstall_choice
        if [[ "$uninstall_choice" =~ ^[Yy]$ ]]; then
            echo "Uninstalling the conflicting packages..."
            emerge --jobs="$(nproc)" --ask=n --quiet --unmerge "${pkgs[@]}"
        else
            echo "No packages were uninstalled."
        fi
    else
        echo "No conflicting packages to uninstall."
    fi
}

# Function to enable system services
enable_services() {
    local de="$1"

    case "$de" in
        kde)
            rc-update add sddm default
            #cat <<EOF > /etc/portage/package.use/geoclue
            #dev-qt/qtpositioning geoclue #EOF
            ;;
        mate)
            echo 'DISPLAYMANAGER="lightdm"' > /etc/conf.d/display-manager
            echo 'XSESSION="Mate"' > /etc/env.d/90xsession
            echo 'user-session=mate' >> /etc/lightdm/lightdm.conf
           ;;
        cinnamon)
            git clone https://github.com/linuxmint/mint-x-icons
            mv mint-x-icons/usr/share/icons/Mint-X /usr/share/icons/Mint-X
            gtk-update-icon-cache /usr/share/icons/Mint-X
            rm -r mint-x-icons
            rc-update add elogind boot
            rc-update add dbus default
            rc-update add display-manager default
            rc-update add openrc-settingsd default
            rc-service dbus start
            rc-service openrc-settingsd start
            rc-service elogind start
            rc-service display-manager start
            echo 'DISPLAYMANAGER="lightdm"' > /etc/conf.d/display-manager
            echo 'user-session=cinnamon' >> /etc/lightdm/lightdm.conf
            ;;
        xfce)
            rc-update add elogind boot
            rc-update add dbus default
            rc-update add display-manager default
            ;;
        lxqt)
         rc-update add elogind boot
         rc-service elogind start
         rc-update add display-manager default
         echo "CHECKVT=7" > /etc/conf.d/display-manager
         echo 'DISPLAYMANAGER="sddm"' >> /etc/conf.d/display-manager
         ;;
    esac
}

# Function to display the menu
show_menu() {
    echo "Select a Desktop Environment to install:"
    echo "1) KDE Plasma"
    echo "2) Cinnamon"
    echo "3) XFCE"
    echo "4) LXDE"
    echo "5) LXQt"
    echo "6) MATE"
    echo "0) Exit"
    read -rp "Enter your choice: " choice
}

# Function to map the user's choice to a desktop environment
map_choice_to_de() {
    case $1 in
        1) echo "kde";;
        2) echo "cinnamon";;
        3) echo "xfce";;
        4) echo "lxde";;
        5) echo "lxqt";;
        6) echo "mate";;
        0) exit 0;;
        *) echo "";;
    esac
}

# Function to check for conflicting packages
check_conflicting_packages() {
    local de="$1"
    local conflicting_packages=()

    # Check for installed packages related to any other desktop environment
    for desktop in "${!desktops[@]}"; do
        if [[ "$desktop" != "$de" ]]; then
            for pkg in ${desktops[$desktop]}; do
                if equery -q list -i "$pkg" >/dev/null; then
                    conflicting_packages+=("$pkg")
                fi
            done
        fi
    done

    # Return the list of conflicting packages as an array
    echo "${conflicting_packages[@]}"
}


# --- Main loop ---
while true; do
    show_menu
    de=$(map_choice_to_de "$choice")

    if [[ -z "$de" ]]; then
        echo "Invalid selection. Try again."
        continue
    fi

    # Check for conflicting packages and ask if user wants to uninstall them
    conflicting_packages=($(check_conflicting_packages "$de"))

    if [[ ${#conflicting_packages[@]} -gt 0 ]]; then
        uninstall_packages "${conflicting_packages[@]}"
    else
        echo "No conflicting packages detected."
    fi

    echo "Installing $de desktop environment..."
    read -r -a pkg_array <<< "${desktops[$de]}"
    install_packages "${pkg_array[@]}"

    enable_services "$de"

    echo
    echo "$de installation complete!"
    echo "You can reboot and start your desktop environment."
    echo
done

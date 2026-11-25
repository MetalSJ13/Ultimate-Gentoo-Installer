# Ultimate-Gentoo-Installer

# The Ultimate Gentoo Installer

This repository contains a Gentoo Linux installation script designed to automate the setup of a secure, optimized, and Btrfs-based Gentoo system with LUKS encryption, Snapper snapshots, and common desktop services. This repo also includes a post-installation script that automatically installs the Desktop Environment of your choice. 

## Features
- Auto-detects available graphics cards and installs the correct package.
- Automatically downloads, verifies, and extracts the stage3 tarball.
- Automatically logs each step in the install process so you can troubleshoot any errors that could occur.
- Uses the Clang library and creates an optimized make.conf file for smoother compile time.
- Uses optimized mounting options for Btrfs (ZSTD compression, noatime, SSD tweaks, etc.)
- Configures kernel boot parameters, grub, sysctl and apparmor for better security.
- Creates a hidden file that acts as a checkpoint for each step in the install process. That way, you install the rest of the system later.


## Prerequisites

Before running these scripts, ensure you have the following: 
- Gentoo Linux Install Media (minimal or gui live image works). Ensure git is installed in your live image so you can clone this repo.
- A UEFI capable system. 

Additionally, be sure to change the following variables for your specific needs:
DISK
TIMEZONE
LOCALE
HOSTNAME

The script contains comments that will tell you which values to change, so make sure to read through it.

## Usage

1. Boot into the Gentoo live environment.
2. Clone this repository or copy the script to the live environment.
3. Assign execution permissions for both scripts (chmod +x)
4. Run the command below as root: 
```bash
./gentoo-auto.sh
```

After the script is finished and you reboot into your new machine, run the post-desktop.sh script to install the Desktop Environment of your choice. 


## Supported Desktop Environments

- KDE Plasma 
- Mate 
- XFCE 
- LXQT  
- Cinnamon 

More Desktop Environments are planned to be added in the future.


## Contributions

If you come across any bugs and want to contribute to the project, feel free to send in a pull request.

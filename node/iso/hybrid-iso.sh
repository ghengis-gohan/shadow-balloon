#!/usr/bin/env bash
# Make an installer ISO bootable from a USB stick on the Jetson.
# bootc-image-builder's aarch64 ISO carries its EFI boot image only as an El Torito (CD-style) entry, with no
# partition table. Jetson UEFI needs a GPT "EFI System" partition to boot a dd'd stick, so this re-wraps the ISO
# with efiboot.img appended as that partition. File contents and the volume label are left untouched.
#
#   sudo ./hybrid-iso.sh output/lantern-<date>.iso        # -> output/lantern-<date>-usb.iso
#
# Run it LAST, after reks-iso.sh: mkksiso rewrites efiboot.img, and the partition must be a copy of the final one.
set -euo pipefail
cd "$(dirname "$0")"
IN=${1:?usage: sudo ./hybrid-iso.sh <in.iso> [out.iso]}
OUT=${2:-${IN%.iso}-usb.iso}
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
[[ -f $IN ]] || { echo "input ISO $IN not found"; exit 1; }
[[ ! -e $OUT ]] || { echo "$OUT already exists, remove it first"; exit 1; }

podman run --rm --privileged -v "$PWD:/work" registry.fedoraproject.org/fedora:42 bash -euc "
  dnf -y -q install xorriso util-linux >/dev/null
  # 1. pull the EFI boot image out of the ISO
  xorriso -osirrox on -indev /work/$IN -extract /images/efiboot.img /tmp/efiboot.img >/dev/null 2>&1
  chmod u+w /tmp/efiboot.img
  # 2. rewrite the ISO with that image appended as GPT partition 2 (type EFI System) and El Torito pointing at it
  xorriso -indev /work/$IN -outdev /work/$OUT \
    -boot_image any discard \
    -append_partition 2 0xef /tmp/efiboot.img \
    -boot_image any appended_part_as=gpt \
    -boot_image any efi_path=--interval:appended_partition_2:all:: \
    -boot_image any cat_path=/boot.catalog \
    -changes_pending yes -commit 2>&1 | grep -E 'Volume id|Writing to|FAILURE|SORRY' || true
  echo '--- partition table (must list an EFI System partition):'
  fdisk -l /work/$OUT 2>/dev/null | grep -E 'Device|EFI System|basic data'
"
ls -la "$OUT"
fdisk -l "$OUT" 2>/dev/null | grep -q 'EFI System' || { echo 'FAILED: no EFI System partition in output'; exit 1; }
echo "ok. write it:  sudo dd if=$OUT of=/dev/sdX bs=4M status=progress conv=fsync"

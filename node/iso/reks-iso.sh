#!/usr/bin/env bash
# Swap the kickstart on an already-built ISO without rebuilding it (new disk target, new secret, new user...).
#   ./make-config.sh ...            # re-render after editing lantern.ks.in
#   sudo ./reks-iso.sh              # -> output/lantern-<date>.iso
# mkksiso comes from lorax, which is painful on Ubuntu, so it runs inside a Fedora container.
# It must run as root (builds the EFI boot image) and on the same architecture as the ISO: the Jetson is aarch64, so is the ISO.
set -euo pipefail
cd "$(dirname "$0")"
IN=${1:-output/bootiso/install.iso}
OUT=${2:-output/lantern-$(date +%Y%m%d-%H%M).iso}
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
[[ -f rendered/lantern.ks ]] || { echo "rendered/lantern.ks missing: run ./make-config.sh first"; exit 1; }
[[ -f $IN ]] || { echo "input ISO $IN not found"; exit 1; }

# FIPS=1 sudo ./reks-iso.sh  -> also puts fips=1 on the INSTALLER's kernel line (the installed system gets it from kargs.d).
EXTRA=""
[[ ${FIPS:-0} == 1 ]] && EXTRA='--cmdline fips=1'

# --rm-args inst.ks drops BIB's pointer to its own osbuild.ks so the new ks.cfg is the only kickstart Anaconda sees.
podman run --rm -it --privileged -v /dev:/dev -v "$PWD:/work" registry.fedoraproject.org/fedora:42 bash -c "
  dnf -y -q install lorax xorriso isomd5sum >/dev/null &&
  mkksiso --debug --rm-args inst.ks $EXTRA --ks /work/rendered/lantern.ks /work/$IN /work/$OUT"
ls -la "$OUT"
echo "verify:  sudo ./verify-iso.sh $OUT"

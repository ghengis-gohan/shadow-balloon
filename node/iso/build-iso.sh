#!/usr/bin/env bash
# Build the Anaconda installer ISO with the node image embedded and the kickstart baked in.
#   sudo ./build-iso.sh quay.io/<org>/lantern-node:0.1
# Runs bootc-image-builder as a privileged container, so the host distro (Ubuntu on the Jetson) does not matter:
# BIB carries its own osbuild/lorax. The node image must already be in ROOT's podman storage on this host.
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=${1:?node image, e.g. quay.io/<org>/lantern-node:0.1}
[[ $EUID -eq 0 ]] || { echo "run with sudo: BIB needs rootful container storage"; exit 1; }
[[ -f rendered/config.toml ]] || { echo "rendered/config.toml missing: run ./make-config.sh first"; exit 1; }

podman image exists "$IMAGE" || { echo "$IMAGE not in root's storage: sudo podman pull $IMAGE (or build it with sudo)"; exit 1; }
mkdir -p output

# anaconda-iso builds the installer from RHEL RPMs, so BIB needs a RHEL entitlement. RHEL hosts mount one
# automatically; on Ubuntu/Fedora provide it: RHSM_DIR holds entitlement/ (the *.pem pair) and rhsm/ (rhsm.conf, ca/).
# Harvest with:  ./get-entitlement.sh <org> <activation-key>
RHSM_DIR=${RHSM_DIR:-$PWD/rhsm-ent}
ENT_MOUNTS=()
if [[ -d $RHSM_DIR/entitlement && -d $RHSM_DIR/rhsm ]]; then
  ENT_MOUNTS=(-v "$RHSM_DIR/entitlement:/etc/pki/entitlement:ro" -v "$RHSM_DIR/rhsm:/etc/rhsm:ro")
  echo "using entitlement from $RHSM_DIR"
else
  echo "note: no $RHSM_DIR — fine on a registered RHEL host, 'no enabled repositories' otherwise (run ./get-entitlement.sh)"
fi

# --security-opt is for SELinux hosts; harmless on Ubuntu.
podman run --rm -it --privileged --pull=newer \
  --security-opt label=type:unconfined_t \
  "${ENT_MOUNTS[@]}" \
  -v "$PWD/rendered/config.toml:/config.toml:ro" \
  -v "$PWD/output:/output" \
  -v /var/lib/containers/storage:/var/lib/containers/storage \
  registry.redhat.io/rhel9/bootc-image-builder:latest \
  --type anaconda-iso --rootfs xfs --config /config.toml \
  "$IMAGE"
ls -la output/bootiso/
echo "ISO: $PWD/output/bootiso/install.iso"

#!/usr/bin/env bash
# Harvest a RHEL entitlement for bootc-image-builder on a non-RHEL build host (Ubuntu on the Jetson).
#   sudo ./get-entitlement.sh <org-id> <activation-key>        -> ./rhsm-ent/{entitlement,rhsm}
# Registers a throwaway UBI container with your activation key and copies its certs out.
# The container is NOT unregistered: unregistering revokes the certs you just copied. It shows up in
# console.redhat.com Inventory as a system named "bib-entitlement"; delete it there when you are done building.
set -euo pipefail
cd "$(dirname "$0")"
ORG=${1:?org id}; KEY=${2:?activation key}
OUT=$PWD/rhsm-ent
rm -rf "$OUT"; mkdir -p "$OUT/entitlement" "$OUT/rhsm"
podman run --rm --hostname bib-entitlement -v "$OUT:/out" registry.redhat.io/ubi9/ubi:latest bash -c "
  subscription-manager register --username='$ORG' --password='$KEY' --name=bib-entitlement >/dev/null &&
  cp /etc/pki/entitlement/*.pem /out/entitlement/ &&
  cp -a /etc/rhsm/. /out/rhsm/ &&
  ls /out/entitlement"
chmod -R go-rwx "$OUT"
echo "entitlement in $OUT  (keep it out of git; .gitignore covers it)"

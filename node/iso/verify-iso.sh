#!/usr/bin/env bash
# Look inside an ISO before burning it: which kickstart is on it, and what the kernel line points at.
# No loop mount needed: reads the ISO with xorriso inside the same Fedora container reks-iso.sh uses.
#   sudo ./verify-iso.sh output/lantern-20261203-0947.iso
set -euo pipefail
cd "$(dirname "$0")"
ISO=${1:?iso path}
[[ -f $ISO ]] || { echo "no such file: $ISO"; ls -la "$(dirname "$ISO")" 2>/dev/null; exit 1; }

podman run --rm -v "$PWD:/work:ro" registry.fedoraproject.org/fedora:42 bash -c "
  dnf -y -q install xorriso >/dev/null
  X='xorriso -indev /work/$ISO -osirrox on'
  echo '== files at ISO root'
  \$X -ls / 2>/dev/null | awk '{print \$NF}'
  echo '== kernel args (grub.cfg)'
  \$X -extract /EFI/BOOT/grub.cfg /tmp/grub.cfg >/dev/null 2>&1 && grep -E 'inst\.ks|fips|linux' /tmp/grub.cfg | head -8
  echo '== kickstart(s)'
  for f in \$(\$X -ls / 2>/dev/null | awk '{print \$NF}' | grep -E '\.ks\$|^ks\.cfg\$|/ks\.cfg\$|\.ks$' | tr -d \"'\" ); do
    echo \"-- \$f\"; \$X -extract /\$(basename \$f) /tmp/k >/dev/null 2>&1 && grep -E 'ignoredisk|clearpart|part |reqpart|ostreecontainer|^user |^sshkey|^network' /tmp/k
  done
"

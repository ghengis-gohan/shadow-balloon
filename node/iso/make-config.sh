#!/usr/bin/env bash
# Render the kickstart (secrets filled in) and the config.toml bootc-image-builder reads.
#   ./make-config.sh ~/pull-secret.json ~/.ssh/id_ed25519.pub
# Output: rendered/lantern.ks  rendered/config.toml   (rendered/ holds secrets — it is .gitignored)
set -euo pipefail
cd "$(dirname "$0")"
PULL=${1:?pull-secret.json path (console.redhat.com/openshift/install/pull-secret, with your quay.io auth merged in)}
KEY=${2:?ssh public key path}

mkdir -p rendered
read -r -s -p "Password for user 'goose' on the node: " PW; echo
HASH=$(openssl passwd -6 "$PW")
SSH_KEY=$(cat "$KEY")
SECRET=$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), separators=(",",":")))' "$PULL")

python3 - "$HASH" "$SSH_KEY" "$SECRET" <<'EOF'
import sys
hash_, key, secret = sys.argv[1:4]
ks = open("lantern.ks.in").read().replace("__PW_HASH__", hash_).replace("__SSH_KEY__", key).replace("__PULL_SECRET__", secret)
open("rendered/lantern.ks", "w").write(ks)
assert "'''" not in ks, "kickstart contains ''' which would break the TOML literal string"
open("rendered/config.toml", "w").write("[customizations.installer.kickstart]\ncontents = '''\n" + ks + "'''\n")
print("wrote rendered/lantern.ks and rendered/config.toml")
EOF
chmod 0600 rendered/lantern.ks rendered/config.toml

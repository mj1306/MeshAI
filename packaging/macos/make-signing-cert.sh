#!/bin/bash
# Make the self-signed certificate Mesh's macOS builds are signed with.
#
# Not a Developer ID: Gatekeeper still treats the app as unidentified, so a
# downloaded copy needs "Open Anyway" once. What it fixes is permissions.
# macOS remembers microphone and folder access by the app's signature, and an
# unsigned (ad-hoc) build gets a new signature every time it's built - so
# every rebuild asked for the microphone again. Signed with this certificate,
# every build has the same identity and permissions stick, on the builder's
# machine and on every peer's across updates.
#
# That only holds while every build uses the SAME certificate, so run this
# once and keep what it makes. Anyone else producing builds needs a copy of
# the ~/.mesh-signing folder, not a certificate of their own.
#
#   packaging/macos/make-signing-cert.sh   # once
#   packaging/macos/build.sh               # every build; signs when this exists
#
# Nothing is added to your keychain: build.sh imports the certificate into a
# temporary keychain for the length of the build.

set -euo pipefail

NAME="${MESH_SIGNING_NAME:-Mesh Self-Signed}"
OUT="${MESH_SIGNING_DIR:-$HOME/.mesh-signing}"
P12="$OUT/mesh-signing.p12"

if [ -e "$P12" ]; then
  echo "$P12 already exists - keep using it."
  echo "A new certificate would give builds a new identity, and every Mac"
  echo "that has granted Mesh permissions would be asked again."
  exit 1
fi

mkdir -p "$OUT"
chmod 700 "$OUT"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# A config file rather than -addext: macOS's LibreSSL is picky about the
# latter. extendedKeyUsage=codeSigning is what codesign looks for.
cat > "$tmp/cert.cnf" <<EOF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
EOF

openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
  -config "$tmp/cert.cnf" -keyout "$tmp/key.pem" -out "$tmp/cert.pem" 2>/dev/null

PASSWORD="$(openssl rand -base64 24)"
# /usr/bin/openssl is LibreSSL, whose default .p12 encryption is the older
# kind macOS's `security import` can read. (OpenSSL 3's default isn't.)
/usr/bin/openssl pkcs12 -export -name "$NAME" \
  -inkey "$tmp/key.pem" -in "$tmp/cert.pem" \
  -out "$P12" -passout "pass:$PASSWORD"
chmod 600 "$P12"

# Read by build.sh. Deliberately not Tauri's APPLE_CERTIFICATE variables:
# Tauri's own import only accepts identities macOS already trusts, which a
# self-signed one isn't, so it fails with "failed to resolve signing identity".
cat > "$OUT/signing.env" <<EOF
MESH_SIGNING_NAME="$NAME"
MESH_SIGNING_PASSWORD="$PASSWORD"
EOF
chmod 600 "$OUT/signing.env"

echo "Made $P12 (valid 10 years) and $OUT/signing.env."
echo "Back up $OUT somewhere safe. packaging/macos/build.sh now signs with it."

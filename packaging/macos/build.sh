#!/bin/bash
# Build Mesh.app and its .dmg: freeze the backend, then bundle it with Tauri.
#
# Signs with the self-signed certificate from make-signing-cert.sh when one
# exists (see that script for why it matters), and ad-hoc otherwise.
#
#   packaging/macos/build.sh
#   -> frontend/src-tauri/target/release/bundle/{macos,dmg}/

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SIGNING_DIR="${MESH_SIGNING_DIR:-$HOME/.mesh-signing}"
cd "$ROOT"

uv run --group build pyinstaller packaging/mesh.spec --noconfirm

if [ -f "$SIGNING_DIR/mesh-signing.p12" ] && [ -f "$SIGNING_DIR/signing.env" ]; then
  # shellcheck source=/dev/null
  source "$SIGNING_DIR/signing.env"

  # Tauri can import a certificate itself (APPLE_CERTIFICATE), but only
  # accepts identities macOS trusts, and a self-signed one isn't. codesign
  # signs with it fine as long as its keychain is on the search list. So the
  # keychain is managed here - created, listed, and always removed again,
  # even if the build fails - and Tauri is given only the identity's name.
  work="$(mktemp -d)"
  keychain="$work/mesh-build.keychain-db"
  keychain_password="$(openssl rand -hex 16)"

  original=()
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"
    original+=("${line//\"/}")
  done < <(security list-keychains -d user)

  cleanup() {
    security list-keychains -d user -s "${original[@]}"
    security delete-keychain "$keychain" 2>/dev/null || true
    rm -rf "$work"
  }
  trap cleanup EXIT

  security create-keychain -p "$keychain_password" "$keychain"
  security set-keychain-settings "$keychain"  # no auto-lock mid-build
  security unlock-keychain -p "$keychain_password" "$keychain"
  security import "$SIGNING_DIR/mesh-signing.p12" -k "$keychain" \
    -P "$MESH_SIGNING_PASSWORD" -T /usr/bin/codesign >/dev/null
  # Lets codesign use the key without a "codesign wants to access" prompt.
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s \
    -k "$keychain_password" "$keychain" >/dev/null
  security list-keychains -d user -s "${original[@]}" "$keychain"

  export APPLE_SIGNING_IDENTITY="$MESH_SIGNING_NAME"
  unset APPLE_CERTIFICATE APPLE_CERTIFICATE_PASSWORD
  echo "Signing with \"$MESH_SIGNING_NAME\""
else
  echo "No certificate in $SIGNING_DIR - building ad-hoc signed."
  echo "Permissions will be asked again after every rebuild; see packaging/macos/make-signing-cert.sh."
fi

(cd frontend && npx tauri build)

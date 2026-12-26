#!/bin/bash
# Only used on the ephemeral GitHub-hosted release runner.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_EVENT_NAME:-}" == push ]]
work=$(mktemp -d "$RUNNER_TEMP/sign.XXXXXX")
keychain="$work/distribution.keychain-db"
cleanup() {
  security delete-keychain "$keychain" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT
umask 077
password=$(openssl rand -hex 32)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 3600 "$keychain"
security unlock-keychain -p "$password" "$keychain"
printf '%s' "$MACOS_CERTIFICATE" | base64 -D > "$work/identity.p12"
security import "$work/identity.p12" -k "$keychain" -P "$MACOS_CERTIFICATE_PASSWORD" -T /usr/bin/codesign
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$password" "$keychain" >/dev/null
security list-keychains -d user -s "$keychain" "$HOME/Library/Keychains/login.keychain-db"
SIGN_IDENTITY=$(security find-identity -v -p codesigning "$keychain" | awk '/Developer ID Application:/ {print $2}')
[[ "$SIGN_IDENTITY" =~ ^[A-F0-9]{40}$ ]]
printf '%s' "$MACOS_NOTARY_KEY" | base64 -D > "$work/key.p8"
export SIGN_IDENTITY NOTARY_KEYCHAIN="$keychain" NOTARY_PROFILE="AgentRoutes-$GITHUB_RUN_ID"
xcrun notarytool store-credentials "$NOTARY_PROFILE" --key "$work/key.p8" \
  --key-id "$MACOS_KEY_ID" --issuer "$MACOS_ISSUER" --keychain "$NOTARY_KEYCHAIN"
unset MACOS_CERTIFICATE MACOS_CERTIFICATE_PASSWORD MACOS_NOTARY_KEY MACOS_KEY_ID MACOS_ISSUER
desktop/macOS/scripts/build.sh "$1"

#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ "$(uname -m)" == arm64 ]] || exit 2
export MACOSX_DEPLOYMENT_TARGET=26.0
version="${1:-$(sed -n 's/^version = "\(.*\)"/\1/p' Cargo.toml | head -1)}"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || exit 2
mkdir -p build dist
work=$(mktemp -d "$PWD/build/macos.XXXXXX")
trap 'rm -rf "$work"' EXIT
app="$work/Agent Routes.app"
resources="$app/Contents/Resources"
mkdir -p "$resources" "$app/Contents/MacOS" "$work/Icon.iconset"
swift build -c release --arch arm64 --package-path desktop/macOS
cargo build --locked --release --target aarch64-apple-darwin -p agent-routes
cp "$(swift build -c release --arch arm64 --package-path desktop/macOS --show-bin-path)/AgentRoutes" "$app/Contents/MacOS"
mkdir -p "$resources/engine"
engine="$resources/engine/agent-routes"
cp target/aarch64-apple-darwin/release/agent-routes "$engine"
sed "s/VERSION/$version/g" desktop/macOS/Info.plist > "$app/Contents/Info.plist"
swift desktop/macOS/scripts/icon.swift "$work/Icon.iconset"
iconutil -c icns -o "$resources/AgentRoutes.icns" "$work/Icon.iconset"
for binary in "$engine" "$app/Contents/MacOS/AgentRoutes"; do
  [[ "$(lipo -archs "$binary")" == arm64 ]]
done
identity="${SIGN_IDENTITY:--}"
for item in "$engine" "$app"; do
  if [[ "$identity" == "-" ]]; then
    codesign --force -s - "$item"
  else
    codesign --force --options runtime --timestamp -s "$identity" "$item"
  fi
  codesign --verify --deep --strict "$item"
done
if [[ -n "${NOTARY_PROFILE:-}" ]]; then
  ditto -c -k --keepParent "$app" "$work/notary.zip"
  auth=(--keychain-profile "$NOTARY_PROFILE")
  if [[ -n "${NOTARY_KEYCHAIN:-}" ]]; then auth+=(--keychain "$NOTARY_KEYCHAIN"); fi
  xcrun notarytool submit "$work/notary.zip" "${auth[@]}" --wait
  xcrun stapler staple "$app"
  xcrun stapler validate "$app"
fi
name="AgentRoutes-$version-macos26-arm64"
# Existing installations look for this exact ZIP name when checking for updates.
ditto -c -k --keepParent "$app" "$work/$name.zip"

mkdir "$work/volume"
ditto "$app" "$work/volume/Agent Routes.app"
ln -s /Applications "$work/volume/Applications"
image="$work/$name.dmg"
hdiutil create -volname "Agent Routes" -srcfolder "$work/volume" -fs HFS+ -format UDZO "$image"
if [[ "$identity" != "-" ]]; then
  codesign --sign "$identity" --timestamp --identifier io.github.stslex.AgentRoutes.dmg "$image"
  codesign --verify --strict "$image"
fi
if [[ -n "${NOTARY_PROFILE:-}" ]]; then
  xcrun notarytool submit "$image" "${auth[@]}" --wait
  xcrun stapler staple "$image"
  xcrun stapler validate "$image"
fi
for file in "$name.dmg" "$name.zip"; do
  mv "$work/$file" "dist/$file"
  (cd dist && shasum -a 256 "$file" > "$file.sha256")
done
if [[ -d "dist/Agent Routes.app" ]]; then mv "dist/Agent Routes.app" "$work/previous.app"; fi
mv "$app" dist/
echo "Built dist/$name.dmg and dist/$name.zip"

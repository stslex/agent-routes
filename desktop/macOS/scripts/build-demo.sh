#!/bin/bash
# Local acceptance build only. No release archive or installer.
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ "$(uname -m)" == arm64 ]] || exit 2
name="Agent Routes Demo"
id=io.github.stslex.AgentRoutes.demo
export MACOSX_DEPLOYMENT_TARGET=26.0
# Keep the LINKEDIT data in proc-macro dylibs for the macOS debug loader.
CARGO_PROFILE_DEV_STRIP=none RUSTFLAGS="${RUSTFLAGS:-} -Cstrip=none" cargo build --locked -p agent-routes
flags=(--package-path desktop/macOS --scratch-path desktop/macOS/.build/demo -c debug -Xswiftc -DAGENT_ROUTES_DEMO)
swift build "${flags[@]}" --product AgentRoutes
bin=$(swift build "${flags[@]}" --show-bin-path)
mkdir -p build
work=$(mktemp -d "$PWD/build/demo.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
dest="$PWD/build/$name.app"
app="$work/$name.app"
resources="$app/Contents/Resources"
mkdir -p "$resources/engine" "$app/Contents/MacOS" "$work/Icon.iconset"
cp "$bin/AgentRoutes" "$app/Contents/MacOS/AgentRoutesDemo"
cp target/debug/agent-routes "$resources/engine/"
plist="$app/Contents/Info.plist"
cp desktop/macOS/Info.plist "$plist"
plutil -replace CFBundleIdentifier -string "$id" "$plist"
plutil -replace CFBundleExecutable -string AgentRoutesDemo "$plist"
plutil -replace CFBundleDisplayName -string "$name" "$plist"
plutil -replace CFBundleName -string "$name" "$plist"
plutil -replace CFBundleShortVersionString -string 0.0.0 "$plist"
plutil -replace CFBundleVersion -string 1 "$plist"
swift desktop/macOS/scripts/icon.swift "$work/Icon.iconset" --demo
iconutil -c icns -o "$resources/AgentRoutes.icns" "$work/Icon.iconset"
codesign --force -s - "$resources/engine/agent-routes"
codesign --force -s - "$app"
codesign --verify --deep --strict "$app"
if [[ -e "$dest" ]]; then
  [[ ! -L "$dest" && "$(plutil -extract CFBundleIdentifier raw "$dest/Contents/Info.plist")" == "$id" ]] || exit 2
  mv "$dest" "$work/previous.app"
fi
if ! mv "$app" "$dest"; then
  if [[ -d "$work/previous.app" ]]; then mv "$work/previous.app" "$dest"; fi
  exit 1
fi
echo "Built $dest"

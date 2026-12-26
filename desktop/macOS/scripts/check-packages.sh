#!/bin/bash
# Run on a disposable macOS account. The installed copy launches the GUI.
set -euo pipefail
cd "$(dirname "$0")/../../.."
version=$1
name="AgentRoutes-$version-macos26-arm64"
(cd dist && shasum -a 256 -c "$name.dmg.sha256" "$name.zip.sha256")
hdiutil verify "dist/$name.dmg"

lab=$(mktemp -d)
volume="$lab/volume"
mounted=false
cleanup() {
  if [[ "$mounted" == true ]]; then
    hdiutil detach "$volume" || return 1
  fi
  rm -rf "$lab"
}
trap cleanup EXIT

mkdir "$volume" "$lab/Applications"
hdiutil attach -readonly -nobrowse -mountpoint "$volume" "dist/$name.dmg"
mounted=true
test "$(readlink "$volume/Applications")" = /Applications
test -d "$volume/Agent Routes.app"
test ! -L "$volume/Agent Routes.app"
app="$lab/Applications/Agent Routes.app"
ditto "$volume/Agent Routes.app" "$app"
hdiutil detach "$volume"
mounted=false

# Test the copy after ejecting the installer. Both channels ship the same app.
ditto -x -k "dist/$name.zip" "$lab/update"
update="$lab/update/Agent Routes.app"
diff -r "$app" "$update"
codesign --verify --deep --strict "$update"
test -x "$update/Contents/MacOS/AgentRoutes"
test -x "$update/Contents/Resources/engine/agent-routes"
desktop/macOS/scripts/check-archive.sh "$app" "$version"
AR_BIN="$app/Contents/Resources/engine/agent-routes" AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py

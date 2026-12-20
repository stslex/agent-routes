#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
python="${PYTHON:-.venv/bin/python}"
version="${1:-$("$python" -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')}"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || exit 2
mkdir -p build dist
work=$(mktemp -d "$PWD/build/macos.XXXXXX")
trap 'rm -rf "$work"' EXIT
app="$work/Agent Routes.app"
resources="$app/Contents/Resources"
mkdir -p "$resources" "$app/Contents/MacOS" "$work/Icon.iconset"
swift build -c release --package-path macOS
cp macOS/.build/release/AgentRoutes "$app/Contents/MacOS"
cp agent_routes/ui/interface.json agent_routes/ui/WorkflowGeometry.js "$resources/"
sed "s/VERSION/$version/g" macOS/Info.plist > "$app/Contents/Info.plist"
swift macOS/scripts/icon.swift "$work/Icon.iconset"
iconutil -c icns -o "$resources/AgentRoutes.icns" "$work/Icon.iconset"
identity="${SIGN_IDENTITY:--}"
args=()
if [[ "$identity" != "-" ]]; then args=(--codesign-identity "$identity"); fi
"$python" -m PyInstaller --noconfirm --clean --onedir --name agent-routes \
  --paths "$PWD" --exclude-module PySide6 --exclude-module agent_routes.desktop \
  --exclude-module tkinter --collect-data mcp --collect-data jsonschema_specifications \
  --distpath "$work/frozen" --workpath "$work/cache" --specpath "$work" --log-level WARN \
  "${args[@]+"${args[@]}"}" macOS/scripts/cli.py
mv "$work/frozen/agent-routes" "$resources/engine"
if [[ "$identity" == "-" ]]; then
  codesign --force -s - "$app"
else
  codesign --force --options runtime --timestamp -s "$identity" "$app"
fi
codesign --verify --deep --strict "$app"
if [[ -n "${NOTARY_PROFILE:-}" ]]; then
  ditto -c -k --keepParent "$app" "$work/notary.zip"
  xcrun notarytool submit "$work/notary.zip" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$app"
  xcrun stapler validate "$app"
fi
archive="AgentRoutes-$version-$(uname -m).zip"
ditto -c -k --keepParent "$app" "$work/$archive"
mv "$work/$archive" "dist/$archive"
(cd dist && shasum -a 256 "$archive" > "$archive.sha256")
if [[ -d "dist/Agent Routes.app" ]]; then mv "dist/Agent Routes.app" "$work/previous.app"; fi
mv "$app" dist/
echo "Built dist/$archive"

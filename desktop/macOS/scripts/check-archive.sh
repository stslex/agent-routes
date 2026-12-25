#!/bin/bash
# Validate an extracted bundle on a disposable macOS runner. Never use the active profile.
set -euo pipefail
app=$1
version=$2
ui="$app/Contents/MacOS/AgentRoutes"
engine="$app/Contents/Resources/engine/agent-routes"
plist="$app/Contents/Info.plist"
test "$(plutil -extract CFBundleIdentifier raw "$plist")" = io.github.stslex.AgentRoutes
test "$(plutil -extract CFBundleShortVersionString raw "$plist")" = "$version"
test "$(plutil -extract LSMinimumSystemVersion raw "$plist")" = 26.0
test "$(lipo -archs "$ui")" = arm64
test "$(lipo -archs "$engine")" = arm64
codesign --verify --deep --strict "$app"
codesign --verify --strict "$engine"

lab=$(mktemp -d)
lab=$(cd "$lab" && pwd -P)
trap 'rm -rf "$lab"' EXIT
unset CODEX_HOME OPENCODE_CONFIG AGENT_ROUTES_BIN
export HOME="$lab/home"
export CFFIXED_USER_HOME="$HOME" XDG_CONFIG_HOME="$HOME/.config" XDG_STATE_HOME="$HOME/.local/state"
mkdir -p "$HOME"
"$engine" init
"$engine" doctor
"$ui" --smoke

# Relaunch against a synthetic 0.x catalog. A preview must not modify the catalog or commands.
export HOME="$lab/legacy"
export CFFIXED_USER_HOME="$HOME" XDG_CONFIG_HOME="$HOME/.config" XDG_STATE_HOME="$HOME/.local/state"
config="$XDG_CONFIG_HOME/agent-routes"
mkdir -p "$config"
echo '{"targets":{"test":{"name":"Test","kind":"codex","model":"offline-test"}},"routes":{"team":{"name":"Team","members":["test"]}},"tray":false}' > "$lab/old.json"
cp "$lab/old.json" "$config/config.json"
"$ui" --smoke
cmp "$lab/old.json" "$config/config.json"
test ! -e "$config/backup-v1/manifest.json"
test ! -e "$HOME/.agents/skills"

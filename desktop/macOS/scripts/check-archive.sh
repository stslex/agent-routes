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
unset CODEX_HOME OPENCODE_CONFIG AGENT_ROUTES_BIN XDG_DATA_HOME
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export AGENT_ROUTES_PATH_ONLY=1
smoke() {
  echo "Testing archive with $1 catalog"
  local log="$lab/$1.log"
  shift
  # A modal sheet or a stalled window must fail this check, not consume the
  # entire CI job. Require the final signal even after a clean early exit.
  /usr/bin/perl -e 'alarm 60; exec @ARGV or die $!' "$ui" --smoke "$@" 2>&1 | tee "$log"
  grep -qx 'Smoke: completed' "$log"
}
export HOME="$lab/home"
export CFFIXED_USER_HOME="$HOME" XDG_CONFIG_HOME="$HOME/.config" XDG_STATE_HOME="$HOME/.local/state"
mkdir -p "$HOME"
"$engine" init
"$engine" doctor
smoke fresh
grep -qx 'Smoke: updater verified extracted app' "$lab/fresh.log"
grep -qx 'Smoke: mouse drag updated layout' "$lab/fresh.log"
grep -qx 'Smoke: light en tab 4' "$lab/fresh.log"
grep -qx 'Smoke: dark ru tab 4' "$lab/fresh.log"
grep -qx 'Smoke: menu bar restored window' "$lab/fresh.log"

# Relaunch against a synthetic 0.x catalog. A preview must not modify the catalog or commands.
export HOME="$lab/legacy"
export CFFIXED_USER_HOME="$HOME" XDG_CONFIG_HOME="$HOME/.config" XDG_STATE_HOME="$HOME/.local/state"
config="$XDG_CONFIG_HOME/agent-routes"
mkdir -p "$config"
echo '{"targets":{"test":{"name":"Test","kind":"codex","model":"offline-test"}},"routes":{"team":{"name":"Team","members":["test"]}},"tray":false}' > "$lab/old.json"
cp "$lab/old.json" "$config/config.json"
smoke legacy --expect-legacy
grep -qx 'Smoke: migration notice' "$lab/legacy.log"
cmp "$lab/old.json" "$config/config.json"
test ! -e "$config/backup-v1/manifest.json"
test ! -e "$HOME/.agents/skills"

# A workflow library alone also constitutes a legacy installation.
export HOME="$lab/library"
export CFFIXED_USER_HOME="$HOME" XDG_CONFIG_HOME="$HOME/.config" XDG_STATE_HOME="$HOME/.local/state"
config="$XDG_CONFIG_HOME/agent-routes"
mkdir -p "$config"
echo '{"items":{"review":{"name":"Review","graph":{"id":"review","nodes":[{"id":"inspect","owners":["self"],"phase":"review","outcome":"Inspect","acceptance":"Report"}]}}}}' > "$lab/library.json"
cp "$lab/library.json" "$config/workflows-v1.json"
smoke library --expect-legacy
cmp "$lab/library.json" "$config/workflows-v1.json"
test ! -e "$config/config.json"
test ! -e "$config/backup-v1/manifest.json"
test ! -e "$HOME/.agents/skills"

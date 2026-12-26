# macOS

Agent Routes 1.0 requires **macOS 26 or newer on Apple Silicon**. The SwiftUI client uses the RyokuDesign package from Sprint. The app embeds one arm64 Rust executable. The worker CLIs and their accounts remain separate installations.

## Install

Choose an `AgentRoutes-VERSION-macos26-arm64.zip` artifact and the matching SHA256SUMS from the same release. Verify the archive before extraction. Move the app to Applications and inspect the signature.

~~~sh
shasum -a 256 -c SHA256SUMS
codesign --verify --deep --strict "/Applications/Agent Routes.app"
engine="/Applications/Agent Routes.app/Contents/Resources/engine/agent-routes"
"$engine" doctor
"$engine" migrate --preview
~~~

Check the [upgrade notes](MIGRATION.md) before opening the app. In Settings connect the MCP client. For a custom client specify the absolute engine path above and `mcp` as the argument. Restart the client, open a working folder, and try `$review Check this diff` after creating the review workflow.

The updater selects only the new macOS 26 arm64 archive. It verifies the asset URL, GitHub digest, bundle identifier, version, signature and the existing Developer ID requirement when present. Finish active workers before replacing the app. Signing and notarization depend on the release configuration.

With **Menu bar** enabled, closing the window leaves the panel running. Click the status item to reopen it. Secondary click opens the menu. A second launch brings the existing window forward. Unsaved drafts survive a window close and a local engine restart. An interrupted save is never sent twice. After an uncertain reply, inspect the saved catalog before retrying. Reset discards a draft. Quit asks about unsaved edits.

The worker must have an executable the sandbox can start. CLI discovery checks the launch path, `~/.local/bin`, Homebrew, and the bundled Codex CLI locations. The Darwin Codex adapter supplies a private Rust file server inside the staged workspace. Read operations are paged and the implementation tool accepts only selected patch paths. A wrapper that needs a separate interpreter or a private package tree outside the sandbox can fail. The engine never falls back to running that worker unrestricted.

## Build and test

Use Xcode 26, Swift 6.2+, Rust with the aarch64-apple-darwin target, Git and the macOS command-line tools.

~~~sh
export MACOSX_DEPLOYMENT_TARGET=26.0
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --locked --workspace
cargo build --locked
AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py -v
swift test --package-path desktop/macOS
~~~

For interactive QA use a disposable macOS account or VM with synthetic data. A Finder or window manager relaunch may drop a temporary `HOME` and reconnect the app to the signed-in user's configuration. Keep a test bundle out of Applications. Opening an existing 0.x catalog displays a preview. Saving changes or refreshing commands still performs migration.

Build and exercise an extracted archive on a **disposable macOS account or VM**. Start in a clean checkout. The build replaces its previous output in `dist`. The archive check launches the GUI.

~~~sh
set -euo pipefail
desktop/macOS/scripts/build.sh 1.0.0
archive=AgentRoutes-1.0.0-macos26-arm64.zip
(cd dist && shasum -a 256 -c "$archive.sha256")
lab=$(mktemp -d)
trap 'rm -rf "$lab"' EXIT
ditto -x -k "dist/$archive" "$lab"
app="$lab/Agent Routes.app"
desktop/macOS/scripts/check-archive.sh "$app" 1.0.0
AR_BIN="$app/Contents/Resources/engine/agent-routes" AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py -v
~~~

The default signature is ad hoc. The script checks architecture, nested signatures, update validation, both themes, all five tabs, a window-local drag, status button activation and two upgrade previews. The Swift tests separately save and reopen the graph layout through Rust. A synthetic button action and mouse events do not establish physical pointer behavior, VoiceOver quality or visual layout on every display. Google login requires a signed Antigravity CLI, its credential scope and the login Keychain. The offline checks use no live sign-ins.

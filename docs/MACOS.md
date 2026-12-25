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

## Build and test

Use Xcode 26, Swift 6.2+, Rust with the aarch64-apple-darwin target, Git and the macOS command-line tools.

~~~sh
export MACOSX_DEPLOYMENT_TARGET=26.0
cargo test --locked --workspace
cargo build --locked
AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py
swift test --package-path desktop/macOS
desktop/macOS/scripts/build.sh
~~~

For interactive QA use a disposable macOS account or VM with synthetic data. A Finder or window manager relaunch may drop a temporary `HOME` and reconnect the app to the signed-in user's configuration. Keep a test bundle out of Applications. Opening an existing 0.x catalog displays a preview. Saving changes or refreshing commands still performs migration.

The local build is ad hoc signed by default. The macOS workflow exercises an extracted copy of the archive using a temporary home. Verify real account integration separately. Google login requires a signed Antigravity CLI, its credential scope and the login Keychain. An unsupported installation must fail closed.

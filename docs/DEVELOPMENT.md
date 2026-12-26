# Building and testing Agent Routes

These instructions are for contributors working from the repository root. To use the app, follow the [Linux](NIX.md) or [macOS](MACOS.md) installation guide.

## Shared engine

The Rust workspace builds the CLI, MCP server, worker supervisor and private desktop protocol. The Qt 6 client uses C++20 and QML. The SwiftUI client uses [RyokuDesign from Sprint](https://github.com/stslex/ryoku-sprint/tree/8989edcaf2c7ec9c3a73a06f6e5ad92217645d47), pinned in [design/RyokuDesign](../design/RyokuDesign) with its MIT license. Both clients use the same local engine and store.

~~~sh
cargo build --locked
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py
~~~

Python is used by the black-box test driver. The [0.x snapshot](../tests/legacy) is retained for migration comparisons. Neither desktop package includes that tree. See the [implementation and verification notes](ENGINE.md).

## Linux

Build and check the package from a checkout on x86_64 Linux with Nix flakes enabled.

~~~sh
nix flake check --no-update-lock-file --print-build-logs
nix build --no-update-lock-file .#agent-routes
./result/bin/agent-routes doctor
./result/bin/agent-routes panel
~~~

For an incremental build of the Qt client, use the development shell.

~~~sh
nix develop
cargo build --locked
cmake -S desktop/linux -B build/linux -G Ninja
cmake --build build/linux
AGENT_ROUTES_BIN="$PWD/target/debug/agent-routes" build/linux/agent-routes-panel
~~~

The flake checks exercise the installed CLI in a disposable home and run a test-only Qt build with one hundred assignments in each editor. The panel test visits all five tabs in English with the light theme and Russian with the dark theme. It enters model names, paths and a step ID via keyboard events, saves with focus still in the field and verifies both saved catalogs after reordering. The test also drags a step, checks undo and variant selection, and removes active filter values during a refresh. QML diagnostics fail the test.

The [Linux workflow](../.github/workflows/nix-flake.yml) runs on pull requests, pushes to main, manual dispatches and release tags. Publication requires a matching `nix-v*` tag. The workflow repeats the suite as an unprivileged user inside a disposable NixOS VM. This step starts real Bubblewrap sandboxes, uses the installed wrapper and checks the local model relay with fake clients. Run it on a KVM-capable Nix builder with `nix build --no-update-lock-file --no-link -L .#isolated-workers`.

To exercise the installed package on your own distribution, use a host with working unprivileged user namespaces.

~~~sh
AR_BIN="$PWD/result/bin/agent-routes" AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py
~~~

The optional package arguments `openCodeCA` and `proxyPorts` configure the OpenCode CA path and named local HTTP proxies. Avoid placing secrets in Nix expressions or the store. A `nix-vMAJOR.MINOR.PATCH` release tag must match the workspace version in `Cargo.toml`.

## macOS

### Verify a downloaded macOS release

Download the DMG and `SHA256SUMS` from the same release into an empty folder. In that folder, run `grep '\.dmg$' SHA256SUMS | shasum -a 256 -c -` and check for `OK` beside the DMG filename. After [installing the app](MACOS.md#install), run `codesign --verify --deep --strict "/Applications/Agent Routes.app"` to check the bundle signature.

### Build and test the app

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

Build and exercise both packages on a **disposable macOS account or VM**. Start in a clean checkout. The build replaces its previous output in `dist`. The package check launches the GUI.

~~~sh
desktop/macOS/scripts/build.sh 1.0.0
desktop/macOS/scripts/check-packages.sh 1.0.0
~~~

The DMG contains the app and a link to `/Applications`. Keep the matching ZIP for the built-in updater. By default the app is ad hoc signed. With the release credentials configured, CI signs and notarizes the app and the disk image, then computes both checksums.

The package check mounts the DMG read-only, verifies the link, copies the app into a temporary Applications directory and ejects the image. It compares the copy with the extracted update ZIP and tests the installed copy. Checks cover architecture, nested signatures, update validation, both themes, all five tabs, a window-local drag, status button activation and two upgrade previews. The Swift tests separately save and reopen the graph layout through Rust. A synthetic button action and mouse events do not establish physical pointer behavior, VoiceOver quality or visual layout on every display. Google login requires a signed Antigravity CLI, its credential scope and the login Keychain. The offline checks use no live sign-ins.

# Building and testing Agent Routes

These instructions are for contributors working from the repository root. To use the app, follow the [Linux](NIX.md) or [macOS](MACOS.md) installation guide.

## Shared engine

The Rust workspace builds the CLI, MCP server, worker supervisor and private desktop protocol. The Qt 6 client uses C++20 and QML. The SwiftUI client uses the MIT-licensed [SlexUi](https://github.com/stslex/SlexUi) package pinned in [Package.swift](../desktop/macOS/Package.swift). Both clients use the same local engine and store.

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

The flake checks exercise the installed CLI in a disposable home and run a test-only Qt build with one hundred assignments in each editor. The panel test visits all six sections in English with the light theme and Russian with the dark theme. It repeats the Russian run at 800 × 540. QML diagnostics fail the test.

The test enters model names, paths and a step ID via keyboard events, saves with focus still in the field and verifies both saved catalogs after reordering. It checks paths containing commas and spaces, numeric limits, incompatible effort settings and a draft hidden while the tray is disabled. Graph tests cover negative coordinates, connections around intermediate steps, undo and variant selection. Other checks exercise activity filters, agent selection, a 201-event log, expanded usage reports, archive recovery and keyboard search.

To save screenshots with a local test build, run these commands from the development shell. Add `AR_COMPACT=1` to exercise the 800 × 540 layout. In a Wayland session, add `AR_WAYLAND=1` to display the test window with Qt’s default renderer. Both modes use a temporary profile.

~~~sh
cmake -S desktop/linux -B build/ui-test -G Ninja -DAR_PANEL_TEST=ON
cmake --build build/ui-test
mkdir -p build/shots
AR_SHOTS="$PWD/build/shots" AR_THEME=dark AR_LANGUAGE=ru python3 -B tests/contracts/panel.py
~~~

The [Linux workflow](../.github/workflows/nix-flake.yml) runs on pull requests, pushes to main, manual dispatches and release tags. Publication requires a matching `nix-v*` tag. The workflow repeats the suite as an unprivileged user inside a disposable NixOS VM. This step starts real Bubblewrap sandboxes, uses the installed wrapper and checks the local model relay with fake clients. Run it on a KVM-capable Nix builder with `nix build --no-update-lock-file --no-link -L .#isolated-workers`.

To exercise the installed package on your own distribution, use a host with working unprivileged user namespaces.

~~~sh
AR_BIN="$PWD/result/bin/agent-routes" AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py
~~~

The optional package arguments `openCodeCA` and `proxyPorts` configure the OpenCode CA path and named local HTTP proxies. Avoid placing secrets in Nix expressions or the store. A `nix-vMAJOR.MINOR.PATCH` release tag must match the workspace version in `Cargo.toml`.

## macOS

### Retry a build that never received a Mac

The [retry workflow](../.github/workflows/macos-retry.yml) listens for completion of the `macOS` workflow on `main`. Only the latest failed push qualifies. It must have a cancelled build with no runner, no steps, an explicit hosted runner allocation failure and a skipped release. Manual cancellations, failures after a step started and versions with an existing tag are excluded.

The original run keeps its version number. After attempts 1, 2 and 3 the minimum waits are 15, 45 and 120 minutes respectively, measured from the end of each attempt. A read-only Ubuntu job waits for the remaining time, checking every five minutes for a newer push or attempt. Manual retries count towards the limit. Checks stop 12 hours after the push run was created or when `main` moves.

A scheduled check runs twice an hour as a fallback. Both triggers share one short job with permission to rerun workflows. It rechecks eligibility immediately before requesting a retry. Completion events are bound to their original run ID and attempt. Before publishing, a retry verifies that its commit is still at the tip of `main`.

Run the policy tests offline with `python3 -B -m unittest discover -s .github/scripts` (Python 3.11 or newer).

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

The package check mounts the DMG read-only, verifies the link, copies the app into a temporary Applications directory and ejects the image. It compares the copy with the extracted update ZIP and tests the installed copy. Checks cover architecture, nested signatures, update validation, both themes, all six tabs, a window-local drag, status button activation and two upgrade previews. The Swift tests separately save and reopen the graph layout through Rust. A synthetic button action and mouse events do not establish physical pointer behavior, VoiceOver quality or visual layout on every display. Google login requires a signed Antigravity CLI, its credential scope and the login Keychain. The offline checks use no live sign-ins.

## Local UI acceptance

Run the Debug demo alongside the installed app. It has a purple icon, a separate bundle identifier, its own panel lock and a persistent profile under `~/Library/Application Support/Agent Routes Demo`. On first launch it creates sample routes, workflows and 77 synthetic activity records. Saving edits affects only this profile. MCP connection changes, account checks, model lists and update checks are simulated. No live model or account is required.

~~~sh
desktop/macOS/scripts/build-demo.sh
open "build/Agent Routes Demo.app"
~~~

Before rebuilding, use **Quit Agent Routes Demo** from the application menu. New demo profiles enable the menu bar, so ⌘Q keeps the old process running. The script uses the active Rust toolchain (1.92 or newer). If the default toolchain is older, prefix the build command with `RUSTUP_TOOLCHAIN=1.92.0` when that toolchain is installed. The demo uses a separate Swift scratch directory and writes no release archive. The release build excludes the demo profile and fixtures.

Use **⌘F** in Activity, Routes, Workflows, Integrations or Usage to focus the visible search field. The shortcut is inactive in the workflow editor and Settings. Opening an integration loads its model catalog automatically. Outside Demo, Antigravity starts an isolated ACP session on the first visit and verifies a bound Google account before that session. Later visits reuse the saved list. Use the circular arrow to refresh. In an assignment, clear the model to let the lead choose again.

In **Workflows**, select a workflow for its summary. Choose **Edit** or **Create → Workflow** to open the [canvas](MACOS.md#workflows). Click a node to open the inspector on the left. Click it again or click the background to return to workflow settings.

- Drag a card to move it. Drag its lower **+** to the step that should run next. Select a connected step and use the cross on a line to remove a dependency. The inspector explains which other links would create a cycle.
- Select a step to show its trash button. Use Delete while the node has focus, or click the trash button. Use the toolbar arrows or ⌘Z and ⇧⌘Z on the canvas to undo and redo. Editing text retains its own undo history.
- Use the mouse wheel, pinch, or hold ⌘ while scrolling on a trackpad to zoom. Two-finger scrolling pans. The bottom-right controls reset to 100%, fit the graph or arrange the steps from top to bottom. Manual positions survive a save. Arrangement is undoable.
- The Android sample has separate research and planning tasks. Both use the read-only investigation phase. The implementation and tests can then run in parallel. Review checks the implementation. The last step checks that delayed search results cannot replace a newer response. Only an untouched stock demo catalog is refreshed automatically.
- The patch scope lists relative files or directories an implementation step may change, for example `app/src/main`. The lead can choose a subset at launch. Allow the lead to choose the paths to avoid hardcoding them for a particular project.

The archive button beside **Create** lists items deleted in that section. The local profile stores each last saved version in `archive-v2.json` beside `config.json` until restored. Unsaved changes and individual graph steps are outside the archive. Restore referenced integrations first, then routes, ordinary workflows and finally sets. Restore will not overwrite another entry using the same ID. Renaming a dependency updates its archived references. A migrated workflow that needs repair returns with command installation disabled.

**Create → Workflow set** opens an allowlist of ordinary workflows. Try the sample `$release` set. Its members can be called in any order. The lead in the current chat makes this choice. In Activity, select the live demo task, click a step to see the reason for the switch, then select an agent for details. The first call of `android` resumes after a review. The second review is a new pass. Select the latest simulated step to pause playback or replay it after completion. It is generated in memory and does not change the stored test runs.

## Interface and package maintenance

The [SlexUi component guide](https://github.com/stslex/SlexUi#where-to-make-a-change) maps the shared colors, glass, typography, hit areas and motion to their sources. The app owns the mapping from execution states to symbols and colors in [AgentMap.swift](../desktop/macOS/Sources/AgentRoutes/AgentMap.swift), navigation and page transitions in [App.swift](../desktop/macOS/Sources/AgentRoutes/App.swift), and graph geometry in [GraphCanvas.swift](../desktop/macOS/Sources/AgentRoutes/GraphCanvas.swift). Keep settings, provider state and workflow semantics in Agent Routes.

Apply `.slexWindowGlass()` once to Dashboard. Keep the backdrop outside DashboardPages so its lifetime is independent of page transitions. SlexUi sets the transparent window and the always-active AppKit material. The rail, buttons and selected rows sample the content inside the window. Keep reading-area backgrounds translucent. SwiftUI focus, keyboard navigation and playback still follow the actual window state.

Check the same selection in front of two different desktop backgrounds in light and dark. Switch applications and back without moving the pointer. Expect a stable control tint as focus changes over a fixed background. The blurred content can change if the window underneath changes. For comparison, enable Reduce Transparency to check the opaque fallback. Restore the original preference after a manual test.

For local design changes use the SlexUi README instructions for SwiftPM edit mode. Test the gallery with `SLEX_UI_WINDOW_TESTS=1 swift test` in the package, then check Demo. Release the package, update the exact tag in [Package.swift](../desktop/macOS/Package.swift) and run `swift package --package-path desktop/macOS resolve`. Commit the manifest and lockfile together. A local checkout should never be required by CI.

In Demo, check the first navigation after a five-second pause, a fast reversal, distant sections, keyboard focus, a click in the empty part of a route and selection of a graph card. Try 800 × 540 and a larger window in light and dark. With Reduce Motion enabled the selection changes immediately. Reduce Transparency uses an opaque surface. Switching sections should preserve scroll positions and drafts.

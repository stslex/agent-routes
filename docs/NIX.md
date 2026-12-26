# Linux

The flake targets x86_64 Linux. The runtime package contains a Rust executable, the Qt 6 panel and wrappers with the required command-line helpers. Worker clients are installed separately. Linux isolation requires working Bubblewrap user namespaces. The Codex worker also needs a private writable directory on `/dev/shm`.

~~~sh
nix flake check --no-update-lock-file --print-build-logs
nix build --no-update-lock-file .#agent-routes
./result/bin/agent-routes doctor
./result/bin/agent-routes migrate --preview
./result/bin/agent-routes panel
~~~

For existing data, read [migration and rollback](MIGRATION.md) before launching the panel. Install the flake through your usual Nix profile or system configuration. Register the installed executable in the client. A store path can change when you rebuild. Check `agent-routes hosts`, update stale entries in Settings and restart the client.

For a custom MCP client choose stdio transport, the absolute path to the installed `agent-routes` and the single argument `mcp`. Open the chat in the intended folder and invoke `$team Investigate the failing test` after creating that route.

`agent-routes tray` opens the background panel when the desktop has a system tray. `agent-routes panel --routes` selects the route editor. `agent-routes bar --watch --details` prints activity for status-bar integrations.

## Development

~~~sh
nix develop
cargo build --locked
cmake -S desktop/linux -B build/linux -G Ninja
cmake --build build/linux
AGENT_ROUTES_BIN="$PWD/target/debug/agent-routes" build/linux/agent-routes-panel
~~~

The flake checks exercise the installed CLI in a disposable home and run a test-only Qt build with one hundred assignments in each editor. The panel test visits all five tabs in English with the light theme and Russian with the dark theme. It enters model names, paths and a step ID via keyboard events, saves with focus still in the field and verifies both saved catalogs after reordering. The test also drags a step, checks undo and variant selection, and removes active filter values during a refresh. QML diagnostics fail the test.

Hermes on Linux uses a profile. Connections imported with Codex login retain that setting and show a warning. Choose **Use Hermes profile** and save to switch. New Codex login connections for Hermes require macOS.

The [Linux workflow](../.github/workflows/nix-flake.yml) runs on pull requests, pushes to main, manual dispatches and release tags. Publication requires a matching `nix-v*` tag. The workflow repeats the suite as an unprivileged user inside a disposable NixOS VM. This step starts real Bubblewrap sandboxes, uses the installed wrapper and checks the local model relay with fake clients. Run it on a KVM-capable Nix builder with `nix build --no-update-lock-file --no-link -L .#isolated-workers`.

In `doctor`, `sandbox_installed` means the tool is present. `sandbox` requires a successful test launch. `codex_sandbox` additionally checks staging on `/dev/shm`. A host can provide Bubblewrap while restricting the required namespaces. Use a compatible environment and keep the host protections enabled. To exercise your own distribution directly, run the suite on a Linux host with working unprivileged user namespaces.

~~~sh
AR_BIN="$PWD/result/bin/agent-routes" AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py
~~~

The optional package arguments `openCodeCA` and `proxyPorts` configure the OpenCode CA path and named local HTTP proxies. Avoid placing secrets in Nix expressions or the store. A `nix-vMAJOR.MINOR.PATCH` release tag must match the workspace version in `Cargo.toml`.

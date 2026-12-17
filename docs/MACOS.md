# Agent Routes for macOS

The native SwiftUI and AppKit application runs on macOS 14 or newer. It includes the same Python routing engine, stdio MCP server and history reader as Linux. Git and the selected client CLIs must be installed separately. The app does not require Qt, a Python installation or Nix.

<img src="macos-menu.png" alt="Menu bar activity for a simulated review in the Atlas project" width="376">

## Set up

1. Download the latest **macos-v** build from [Releases](https://github.com/stslex/agent-routes/releases). Choose arm64 for Apple Silicon or x86_64 for Intel. Verify the archive against the published SHA256SUMS. Check the release notes for signing status. Gatekeeper can block an ad hoc build downloaded from the web. A local build from reviewed source is also available below.
2. Unzip and move **Agent Routes.app** into a writable Applications directory, for example `~/Applications`. Start it before registering a host. Keep this location stable across upgrades. The server command points into the application bundle.
3. In **Integrations** configure the client, model, effort levels and Hermes profile if applicable. Set the member order and task limit in **Routes**. **Sync Route Skills** refreshes explicit commands in `~/.agents/skills`.
4. In **Projects** choose a Git root. Registration allows the Codex host and Hermes worker. Antigravity enables both host and worker. Review each additional grant before sharing the filtered checkout with a provider. The snapshot can still include embedded secrets.
5. Use **MCP Hosts** to install an entry in a detected client, then start a fresh chat. Installation grants no project access. Invoke a configured command such as `$work-glm review my changes against HEAD`. The chat remains responsible for verifying and applying any patch.
6. **Activity** shows all active workers and recent runs. A click on a worker opens its report, recent tool events and patch path. Independent reviews unlock together. Hermes skill drafts require local approval. Closing the window keeps the indicator running when enabled. Use ⌘1 through ⌘6 to change sections, ⌘, for Settings and ⌘Q to quit the UI. Workers have a separate supervisor.

The menu shows only workers started through this MCP server. The origin reads **host → project · route**. A click opens the full inspector. The menu excludes absolute paths, goals, provider errors, credentials and report text. Use safe task titles.

The CLI is also usable directly. Adjust the prefix to match your installation.

```sh
cli="$HOME/Applications/Agent Routes.app/Contents/Resources/engine/agent-routes"
"$cli" doctor
"$cli" hosts
"$cli" bar --details
"$cli" panel --routes
```

The app and CLI use the same XDG settings and state as [Linux](../README.md#boundaries). Use the same overrides in the host and panel. Finder has a limited PATH. The bundled engine also searches `~/.local/bin`, both Homebrew locations, and the bundled Codex CLI in standard app locations. A detected desktop host does not imply a compatible worker executable or a valid login.

## Worker boundary

The supervisor launches the selected executable through `/usr/bin/sandbox-exec` with a deny-by-default profile. This system utility is deprecated and platform-dependent. A missing or unusable sandbox stops the run. There is no unconfined fallback. Every worker gets a unique project copy and temporary home, a restricted environment, a new process group and a parent monitor. Only implementation copies are writable. Patch validation still enforces the task paths. An abrupt crash can leave private material in the state directory or a `/private/tmp/ar-*` directory. This is for trusted client binaries, not a VM for hostile code.

- Hermes ACP uses a dedicated temporary profile and the selected profile's read-only skills. The standard Hermes installer and virtual-environment entry points are supported. OpenCode and Z.ai use the existing OpenCode 2 adapter. Relayed workers get independent loopback ports and random bearer tokens. Only the parent holds the provider credential. See [provider requirements](../README.md#add-a-worker).
- Antigravity ACP on Mac requires the standalone `agy` executable and [Gemini API key mode](https://antigravity.google/docs/install/). Make `GEMINI_API_KEY` available to the MCP server through the host environment. This may incur separate API charges. The desktop Keychain login is not shared.
- Codex coordination and Codex execution are separate. A worker requires a file-backed `auth.json`. Its shell is disabled and a private snapshot MCP helper provides file operations. Codex and Antigravity clients have direct HTTPS access. The local Codex 0.178.0 offline check stopped at managed preference synchronization under Seatbelt. Treat Codex worker execution as experimental. This does not affect use as an MCP host. Worker failures never switch providers.

Tests use throwaway repositories, fixture clients and local sockets. No CI test uses paid provider credentials or validates a real account.

## Updates

The app checks the public [GitHub releases API](https://docs.github.com/en/rest/releases/assets) at launch and every six hours, unless disabled in Settings. It sends no project or run data. **Check for Updates…** works on demand. A newer stable matching architecture is offered in Settings and the menu. Installation requires confirmation and zero active workers. The app checks the exact repository and asset URL, GitHub's SHA-256 digest, bundle identifier, version and code signature before an atomic swap on the same volume. A Developer ID build also checks the previous signing requirement. An ad hoc build trusts the GitHub repository and HTTPS for authenticity. Restart any open host sessions to load the new embedded engine.

## Build and verify

Use Xcode with Swift 5.10 or later and Python 3.13 on a Mac. Run from the repository root.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e '.[desktop]' 'pyinstaller>=6.15,<7' ruff
.venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check agent_routes tests macOS/scripts
macOS/scripts/build.sh
TEST_APP="$PWD/dist/Agent Routes.app" swift test --package-path macOS
.venv/bin/python macOS/scripts/smoke.py "dist/Agent Routes.app"
```

The optional desktop extra enables Qt regression tests. PyInstaller excludes Qt from the shipped app. The build script accepts an explicit three-part version and otherwise uses the project version. Outputs are under `dist/`. The GitHub workflow builds both architectures, extracts each archive and checks the bundled MCP server, worker isolation, cancellation, report and patch handling. PRs and manual runs only build and test. Each successful push to `main` publishes a separate `macos-v0.4.<workflow run number>` release at the tested commit. Numbers may skip. The Nix workflow remains tag-driven.

By default the build uses an ad hoc signature. For [Apple notarization](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution/) set repository secrets `MACOS_CERTIFICATE` (base64 Developer ID Application P12), `MACOS_CERTIFICATE_PASSWORD`, `MACOS_NOTARY_KEY` (base64 App Store Connect team API P8), `MACOS_KEY_ID` and `MACOS_ISSUER`. Signing credentials are only passed to the push build. Once the certificate is configured, a signing or notarization failure stops publication.

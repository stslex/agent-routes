# Agent Routes for macOS

**Routes → Workflow** opens the optional [Coordination v1 editor](COORDINATION.md). Codex and Hermes using the same login share ChatGPT quota. Keep coordination off until you verify the local bindings.

The native SwiftUI and AppKit application runs on macOS 14 or newer. It includes the same Python routing engine, stdio MCP server and history reader as Linux. Git and the selected client CLIs must be installed separately. The app does not require Qt, a Python installation or Nix.

<img src="macos-menu.png" alt="Menu bar activity for a simulated review in the Atlas project" width="376">

## Set up

The [setup assistant](GUIDE.md#setup-assistant) appears the first time you bring the window forward. A menu bar launch leaves it closed until then. Reopen it with **⌘, → General → Open setup assistant**. Choose a task and leading client, review the optional local summary and copy the edited prompt into your chat. No request goes to an AI service from this window.

1. Download the latest **macos-v** build from [Releases](https://github.com/stslex/agent-routes/releases). Choose arm64 for Apple Silicon or x86_64 for Intel. Verify the archive against the published SHA256SUMS. Check the release notes for signing status. Gatekeeper can block an ad hoc build downloaded from the web. A local build from reviewed source is also available below.
2. Unzip and move **Agent Routes.app** into a writable Applications directory, for example `/Applications` or `~/Applications`. Start it before registering a host. Keep this location stable across upgrades. The server command points into the application bundle.
3. In **Integrations** configure the client, model, effort for each phase and Hermes profile if applicable. Set the member order, concurrent worker limit and [review workflow](GUIDE.md#choose-a-review-workflow) in **Routes**. **Sync Route Skills** refreshes explicit commands in `~/.agents/skills`.
4. Choose access under **Projects** or [run without registering a project](GUIDE.md#run-without-registering-a-project) using **Settings → General → Allow all**. With the switch off, register a Git root. By default, registration allows the Codex host and Hermes with custom providers. Enable the **Codex · OpenAI** worker grant for Codex CLI and for Hermes using the Codex login or the OpenAI API. Antigravity enables both host and worker. Review each additional grant before sharing the filtered checkout with a provider. The snapshot can still include embedded secrets. For tighter access, enable **Restrict hosts and integrations**, explicitly select each host and worker, then save. Reopen the project to check a route against the saved grants.
5. Use **MCP Hosts** to install an entry in a detected client, then start a fresh chat. New hosts follow the current access mode, including **Allow all**. Invoke a configured command such as `$work-glm review my changes against HEAD`. The chat remains responsible for verifying and applying any patch.
6. **Activity** shows all active workers and recent runs. A click on a worker opens its report, recent tool events and patch path. Independent reviews unlock together. Hermes skill drafts require local approval. Closing the window keeps the indicator running when enabled. Use ⌘1 through ⌘6 to change sections, ⌘, for Settings and ⌘Q to quit the UI. Workers have a separate supervisor.

The menu shows workers started through this MCP server. The number beside the icon counts workers occupying slots. Hover or open the menu to see the running and queued counts separately. A clock means every live worker is waiting. The list puts running workers first, followed by queued workers, then recent results if space permits. Scroll for additional rows. The origin reads **host → project · route**. Live rows include the worker number and the first six characters of the run ID. A click opens the full inspector and keeps the selected run available if it finishes outside the recent history window. The menu excludes absolute paths, goals, provider errors, credentials and report text. Use safe task titles.

### Window and background behavior

- In **Settings → General**, turn on **Keep Agent Routes in the menu bar when the window closes** and click **Save Settings** at the top right or press **⌘S**. Closing the window keeps the indicator available. A new run can also start the indicator in the background. Turn this off to exit the UI when you close the window.
- When trying a separate build, quit the running app with **⌘Q** first. Only one panel can open for the same state directory. Check the build name in **Settings → Software update**. Opening a separate copy leaves the MCP command pointing to its original location. Both copies use the same settings by default, so update the engine before saving options that an older version cannot read.
- Use **Open Activity**, the gear, or a worker in the menu bar to bring the window back. **⌘Q** quits the UI. To stop a worker, use the controls in **Activity**.
- **Settings → Login → Open Agent Routes at login** opens the app when you sign in to macOS. This separate system setting takes effect immediately. If macOS requests approval, use **Open Login Items…** to manage it in System Settings.

To [move routes between machines](GUIDE.md#move-a-route-between-linux-and-macos), open **Routes → Portable presets**. Use **Export Preset** to inspect and copy JSON, or **Import Preset** to preview it and select local integrations. A Linux Antigravity login does not transfer to the Mac. Check the local authentication method and budget in **Projects** before running the new route.

The CLI is also usable directly. Adjust the prefix to match your installation.

```sh
cli="/Applications/Agent Routes.app/Contents/Resources/engine/agent-routes"
"$cli" doctor
"$cli" hosts
"$cli" bar --details
"$cli" panel --routes
```

The app and CLI use the same XDG settings and state as [Linux](GUIDE.md#boundaries). Use the same overrides in the host and panel. Finder has a limited PATH. The bundled engine also searches `~/.local/bin`, both Homebrew locations, and the bundled Codex CLI in standard app locations. A detected desktop host does not imply a compatible worker executable or a valid login.

## Model IDs and local checks

In **Integrations** choose the account first, then pick a visible model row or paste the ID into **Model ID**. Routes, Workflow Policy and the node inspector also list the choices inline. Use **Refresh models** to update a Codex or Hermes Codex login listing when needed. For a Hermes profile, use its `model.default` value (`default` is the main profile). For Antigravity copy an ACP selector ID for the selected login. For OpenCode keep the entire `provider/model` string. Z.ai uses `zai-coding-plan/<id>` for plan quota or `zai/<id>` for API billing. [Model sources and retry steps](GUIDE.md#choose-a-model) also cover manual entry and offline use.

Choose **Test connection** beside a saved Antigravity integration. Select a host and project to see separate registration, CLI, isolation, credential presence and grant checks. Compare with `agent-routes doctor --host codex --integration neon --project "$PWD"` in Terminal and `routes_diagnose` in the coordinating host. Substitute the host ID and saved integration ID you selected. Different environments can disagree. A customized MCP command needs manual review against the stable launcher in **MCP Hosts**. Preserve custom arguments and keep keys out of the registration file. Restart the host after fixing its environment.

**Verify model with Google** can consume quota or incur API charges. It checks ACP and the saved implementation effort in a disposable empty workspace after confirmation. No project or inference prompt is sent. **Refresh models** can also contact the selected provider. Neither action runs automatically.

## Run Codex and Hermes together

1. Install the standalone Codex CLI with its matching `codex-code-mode-host`. Sign in to ChatGPT through Codex CLI and check `codex login status`. Update a standard Hermes source installation with `hermes update --backup`.
2. In **Integrations** add a Codex worker and a Hermes worker. For the latter, select **Use Codex CLI login**. Select a model row or enter an available ID. Both use the same account quota. This setting applies only to this integration. The app leaves your regular Hermes login, model and gateway alone.
3. In **Projects** grant Codex worker access to the selected Git root. In **Routes** create a route containing both integrations. Set **Concurrent worker limit** to 1 to run them in sequence or 2 to allow both to run together. Give each worker a separate assignment for implementation. A review shares one assignment with both.

The login relay reads the current access token and account ID in the supervisor at job start. It never writes to the login file or copies the login to Hermes. Only a temporary per-job key reaches the client. The relay accepts the selected model at one loopback endpoint, pins reasoning effort and forwards Responses requests to ChatGPT over HTTPS. Refresh expired credentials in Codex CLI before retrying. This mode uses no named profile, saved skills or skill drafts.

For paid Hermes API use, leave **Use Codex CLI login** off and select the profile configured for OpenAI Responses, such as `default`. Check the integration and its route preview before launching. A paid default profile can coexist with a separate integration that uses ChatGPT. On macOS, setting `AGENT_ROUTES_NO_PROFILE_SKILLS=1` on the MCP server excludes personal profile skills and removes the skills toolset for isolated comparisons.

## Antigravity with Google sign-in

Both login modes use the standalone command `agy acp`. ACP is the protocol. **Login** determines the account, available models and quota. To compare local prerequisites without editing the saved integration or opening a network session, run the following checks.

```sh
"$cli" doctor --host codex --integration neon --project "$PWD" --agy-login google
"$cli" doctor --host codex --integration neon --project "$PWD" --agy-login gemini
```

Omit `--agy-login` to check the saved mode. The override applies only to the local check, including its project grant evaluation. It never switches the worker used by a route.

Install the [standalone CLI](https://formulae.brew.sh/cask/antigravity-cli) with `brew install --cask antigravity-cli`. Run `agy login --status` and, if needed, `agy login` in Terminal. In **Integrations** edit Antigravity, choose **Login → Google login (agy)**, select a model ID for that account and save. Enable the route and grant Antigravity access only to the intended projects. This uses the [CLI's Google account](https://antigravity.google/docs/install/) and its model quota.

Google login is opt-in. The app verifies the Google signature of the native CLI before launching it. The CLI can run Apple's `/usr/bin/security` to use the login keychain. Inside the worker sandbox only this tool can read the entire encrypted `login.keychain-db` file. macOS controls access to individual items. The sandbox cannot restrict the tool to a single Google entry. Only use this mode with a trusted CLI. Agent Routes passes no API key in this mode and does not copy the keychain. If login fails, check `agy login --status` and unlock the login keychain.

The CLI login marker and Keychain file cannot establish which Google account is active. In a restricted project, grant the exact destination in **Projects** and use [Verify Antigravity account](COORDINATION.md#worker-access-in-workflow-policy) in **Workflows → Policy**. The signed CLI checks Google sign-in in an empty sandbox and repeats the check before each managed launch. The project grant alone cannot authorize ordinary Google login in a restricted project. Ordinary retries with Google login remain unavailable.

Existing integrations without Google login retain **Gemini API key** mode. Provide `GEMINI_API_KEY` to the MCP server through the host environment. API charges may apply. This mode does not enable the Keychain helper. The worker never switches authentication modes automatically.

## Worker boundary

The supervisor launches the selected executable through `/usr/bin/sandbox-exec` with a deny-by-default profile. This system utility is deprecated and platform-dependent. A missing or unusable sandbox stops the run. There is no unconfined fallback. Every worker gets a unique project copy and temporary home, a restricted environment, a new process group and a parent monitor. Only implementation copies are writable. Patch validation still enforces the task paths. An abrupt crash can leave private material in the state directory or a `/private/tmp/ar-*` directory. This is for trusted client binaries, not a VM for hostile code.

- Hermes ACP uses a dedicated temporary profile. For a standard Hermes 1.x source install the app starts an in-process ACP session with the selected Python environment, without starting a persistent gateway. Profile mode uses the selected profile's read-only skills with a custom Chat Completions provider or the OpenAI Responses API. Enter `default` for the main Hermes profile. OpenAI API keys use separate API billing. OpenCode and Z.ai use the existing OpenCode 2 adapter. Relayed workers get independent loopback ports and random bearer tokens. Only the parent holds the provider credential. See [provider requirements](GUIDE.md#add-a-worker).
- Antigravity ACP runs the native executable behind Homebrew's shell wrapper with its self-updater disabled. Its embedded service listens on a local port. In Google login mode `HOME` points to the user home for keychain discovery. The sandbox allows the CLI to read its credential scope file, with `--gemini-dir` pointing to disposable settings and history. Other files in the home directory remain outside the worker's allowed paths.
- Coordination and Codex worker execution are separate. A worker requires a file-backed `auth.json`. The supervisor places a read-only copy of the checked login in the temporary worker home and removes it during cleanup. The sandbox permits managed preference synchronization for Codex, system CA verification and its companion tool host. The shell is disabled. A private snapshot MCP helper supplies list and read operations plus writes during implementation. The worker is instructed to read applicable `AGENTS.md` files through that helper because automatic discovery tries to start a second sandbox. Codex and Antigravity clients have direct HTTPS access. Worker failures never switch providers.

CI tests use throwaway repositories, fixture clients and local sockets. In a logged-in Mac session, exercise the native workflow gestures, then test background startup and reopening the packaged app with isolated settings and no model requests.

```sh
TEST_PANEL_UI=1 swift test --package-path macOS --filter WorkflowInteractionTests
TEST_PANEL_UI=1 TEST_APP="$PWD/dist/Agent Routes.app" swift test --package-path macOS --filter PanelLaunchTests
```

For a manual check, close the window with the menu bar enabled. Click **Open Activity** from another app, minimize the window, then click the gear. Repeat after hiding the app with **⌘H**. Verify that one window appears on the requested page, the sidebar responds to clicks on both pages, and the menu stays available after closing the window.

The following opt-in checks use your real Codex account or, with `--agy`, the Google login described above. They consume model quota. Each run creates a temporary Git repository, settings and history. Every worker must report a random marker and each implementation patch must apply cleanly to the untouched checkout.

```sh
.venv/bin/python macOS/scripts/live.py "$HOME/Applications/Agent Routes.app" implement --model "$MODEL"
.venv/bin/python macOS/scripts/live.py "$HOME/Applications/Agent Routes.app" review --model "$MODEL"
.venv/bin/python macOS/scripts/live.py "$HOME/Applications/Agent Routes.app" implement --agy --model gemini-4-neon
.venv/bin/python macOS/scripts/live.py "$HOME/Applications/Agent Routes.app" review --agy --model gemini-4-neon
```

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

The optional desktop extra enables Qt regression tests. PyInstaller excludes Qt from the shipped app. The build script accepts an explicit three-part version and otherwise uses the project version. Outputs are under `dist/`. The GitHub workflow builds both architectures, extracts each archive and checks the bundled MCP server, worker isolation, cancellation, report and patch handling. Setting `TEST_APP` also runs the in-process AppKit gesture test on both architectures. PRs and manual runs only build and test. Each successful push to `main` publishes a separate `macos-v0.5.<workflow run number>` release at the tested commit. Numbers may skip. The Nix workflow remains tag-driven.

By default the build uses an ad hoc signature. For [Apple notarization](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution/) set repository secrets `MACOS_CERTIFICATE` (base64 Developer ID Application P12), `MACOS_CERTIFICATE_PASSWORD`, `MACOS_NOTARY_KEY` (base64 App Store Connect team API P8), `MACOS_KEY_ID` and `MACOS_ISSUER`. Signing credentials are only passed to the push build. Once the certificate is configured, a signing or notarization failure stops publication.

### Coordination verification on a second Mac

Use a disposable home and local Git fixture with no account credentials. Run the build, Swift tests and packaged smoke commands above on macOS, including `WorkflowTests`. The Linux Swift parser cannot test SwiftUI or Seatbelt.

- [ ] Open **Routes → Workflow** and load the Android example. Compare vertical and horizontal layouts. Pan, pinch and fit the graph. Change a color under **Agents**, move a card, reconnect a dependency under **Links**, delete it, undo, redo, save and reopen. Compare the reopened fields and dependency order with the shared fixture.
- [ ] Start in menu bar mode, reveal the dashboard and dismiss setup. Reopen the panel, then open the assistant in Settings. Check both languages, choose a host and project, edit a prompt and copy it. Verify the copied text excludes the project path and that turning off the summary removes all local counts.
- [ ] Select an alternate model directly in a route, set a different policy model and override it in a node. Check the inspector and graph card, save, reopen, restore inheritance and remove the member. Verify that changing the route leaves the integration default intact. On a restricted fixture project check each model grant independently.
- [ ] Use a fake model listing, close and reopen Integrations, and check that the cached ID remains selected. Inspect both appearances and use a failed refresh to verify the expired label.
- [ ] Review a manual self-only policy in the native form. Change a field and verify that approval requires a new inspection. Check the Host preview without installing anything.
- [ ] Check that cycles fail, coordinates preserve the revision and the simulation starts no worker. Import a portable graph and confirm it requires local mappings and project access.
- [ ] Run the synthetic Hermes Codex login isolation tests. Verify the temporary home, relay-only bearer, absence of shared skills and memory, and the approved recipe hash. Check that the Linux login path remains disabled.
- [ ] Use a fake worker for cancellation and queue recovery. Reopen Activity and check the same receipt and generation. Pause and revoke the test grant and remove any test instruction fragment.
- [ ] Open **Routes → Workflow → Runs** with the [local delivery example](DELIVERY.md). Add the unplanned criterion, expand its evidence, edit the tree and try confirming the previous proof. Renew the stale review and check that no worker starts automatically. Check that the selected project's data clears on switching projects.
- [ ] With an isolated fake app-server and disposable login, compare Codex and Hermes in **Check project plan**. Verify shared windows, offline reopen, failed refresh, account switch and expiration. Run the native SwiftUI and Seatbelt checks above before claiming native coverage.

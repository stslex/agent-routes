# macOS roadmap verification

## Release baseline

On 18 December 2026 the test machine ran macOS 27.2.1 (26B131), arm64 with 16 GiB RAM. The installed application reported 0.4.12. The release tag and source used for the tests resolve to `eb991a0576e7f7d13419c78a59de6a44cf4e0870`. The previous local dist bundle was 0.4.4. The installed binary was identified by its version, without an independent archive hash comparison.

| Check | Observation before changes |
| --- | --- |
| [#2](https://github.com/stslex/agent-routes/issues/2) packaged launch | With the other panel closed, `TEST_PANEL_UI=1` and `TEST_APP` pointing at the installed bundle, PanelLaunchTests executed once with zero failures. The process started as an accessory with zero layer-zero windows and reopened as a regular app with one. |
| Sidebar, ⌘1 and ⌘, | Accessibility inspection showed Activity and Settings selected on both paths. Returning to Activity retained the selected worker. Stage Manager returned a thumbnail for the background window, so the geometry measurements below use AppKit directly. |
| CLI and reopening | With the installed panel already running, calling `tray` twice, then `panel --routes`, kept the original PID. The selected sidebar row and window title both became Routes. Repeating after ⌘H also surfaced Routes. After ⌘M, selecting the window in the Window menu allowed keyboard navigation again. The original MCP Hosts tab was restored. |
| Resize reproduction | Construct the release Dashboard in the same full-size-content NSWindow, open Settings and resize to 930 × 575 pt. Switch to Activity. Its minimum height changed from 572 to 592 and the actual height grew by 17 pt. |
| Menu reproduction | Present the release Indicator in an NSPopover anchored below a real status button with six fixture workers. On a 1512 × 982 pt display the visible top was y=948. The view fitted 350 × 517, the popover reported 320 × 320 and its window ended at y=1151. |
| [#3](https://github.com/stslex/agent-routes/issues/3) local checks | The bundled doctor in a terminal and a minimal PATH found agy and sandbox-exec. The standalone CLI reported 1.5.32 and supported acp and models help. A saved integration appeared as configured even without an API key. Both Codex and Antigravity registrations reported conflicts. The Codex entry pointed at a former installation. |
| MCP | A fresh stdio session with the installed engine under the Codex host identity could read the registered root. Preview blocked the Gemini API assignment for a missing GEMINI_API_KEY. This tests that subprocess environment. The existing Codex connection to the former path could not be queried from this chat. No host files, project permissions or login items were edited. |

The baseline used local checks only. Offline tests cover protocol negotiation with an empty workspace, model and thought-level checks, denied selections, separate login modes and sanitized errors. The coordinator's approved ChatGPT work sessions are separate from synthetic provider tests.

## Overlapping synthetic runs · [#9](https://github.com/stslex/agent-routes/issues/9)

Run `.venv/bin/python macOS/scripts/pressure.py` from the checkout. These numbers use the release engine at eb991a0 on the Mac above. Each case uses 40 modules × 40 generated files, 26,214,408 bytes including an eight-byte uncommitted edit. Every invocation has one fake worker. The script runs the real supervisor and snapshot preparation with local fixture recipients and reproduces the workspace copy up to client startup. No provider, network or signing key is needed.

Each cell reports the median of three trials. Parentheses give the readiness range. Readiness starts in the supervisor after Python imports and ends when the last simulated worker has a copy. Peak RSS sums the sampled supervisor processes, excluding Git children and real clients. Disk counts allocated space in the runs directory at readiness. History time covers reading both menu and Activity data with 26 newer completed runs. It excludes drawing the UI. Cleanup time includes cancellation and process exit.

| Phase | Runs | Ready (s) | RSS (MiB) | Disk (MiB) | History (ms) | Cleanup (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Investigation | 1 | 2.02 (1.93–2.02) | 58.66 | 56.75 | 5.32 | 0.68 |
| Investigation | 2 | 2.42 (2.31–2.59) | 120.42 | 113.49 | 6.37 | 0.71 |
| Review | 1 | 2.01 (1.97–2.10) | 59.83 | 56.82 | 4.92 | 0.67 |
| Review | 2 | 2.35 (2.32–2.49) | 117.25 | 113.63 | 6.31 | 0.75 |
| Implementation | 1 | 1.95 (1.92–1.96) | 59.20 | 56.75 | 5.67 | 0.66 |
| Implementation | 2 | 2.31 (2.29–2.37) | 119.08 | 113.49 | 5.26 | 0.75 |

All 18 trials kept older active workers visible and cancellable. The supervisor removed workspaces, source, index, temporary task specs and review diff after cancellation. Overlapping preparations raised median latency by 17–20% while doubling the working copies. Snapshot staging and copying dominate the measured history reads. The fixture does not isolate CPU from disk contention or measure model memory. These measurements predate the per-route queue. They do not measure scheduling across runs or establish a machine-wide limit.

Repeating all 18 trials on the local changes with the additional file digest gave these results. The same visibility, cancellation and cleanup checks passed in every trial.

| Phase | Runs | Ready (s) | RSS (MiB) | Disk (MiB) | History (ms) | Cleanup (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Investigation | 1 | 2.10 (2.09–2.12) | 58.31 | 56.75 | 5.32 | 0.73 |
| Investigation | 2 | 2.51 (2.45–2.57) | 118.09 | 113.51 | 5.35 | 0.76 |
| Review | 1 | 2.13 (2.09–2.16) | 59.56 | 56.82 | 5.48 | 0.72 |
| Review | 2 | 2.56 (2.53–2.62) | 120.22 | 113.65 | 5.35 | 0.76 |
| Implementation | 1 | 2.10 (2.10–2.14) | 58.89 | 56.75 | 4.95 | 0.72 |
| Implementation | 2 | 2.45 (2.42–2.53) | 119.02 | 113.51 | 6.11 | 0.74 |

## Local implementation against eb991a0

The window regression test now checks the actual Dashboard, title and Routes toolbar in a logged-in session. The window stayed at 930 × 575 pt. With 6 → 0 → 1 → 6 rows the indicator content heights were 519 → 154 → 192 → 519 pt, always ending at y=941 below the visible top at 948. AppKit draws the arrow into the status area. Small secondary screens are covered by geometry fixtures.

An instrumented temporary build used the same status button and popover with a disposable engine home. After both close and hide, pressing the status button and then the accessibility action for **Open Activity** or the **Settings** gear revealed the requested section. All four combinations produced one visible, focused main window at 930 × 575 pt, closed the popover and retained the original status item. The minimize calls did not produce an observable miniaturized state in this session, so that path remains unverified.

| Synthetic walkthrough | Previous label | Current interpretation |
| --- | --- | --- |
| New setup with a saved target | Configured | Settings saved, login and quota unverified |
| Registered host, denied worker | Allowed | Separate host and recipient checks. Review the missing worker grant in Projects. |
| App only | Configured | Missing CLI. Install the standalone client. Version and ACP remain unchecked. |
| Two-person review, second reviewer cancelled | Incomplete review · 1/2 | 1 of 2 reviewers completed successfully. The cancelled reviewer is identified separately. |
| No matching rate | Unknown | No applicable rate or complete usage. A measured zero is still a number. |

The macOS packaged helper detected version 1.5.32 and ACP with networking denied in the probes. The CLI writes help to stderr, so the parser consumes both bounded streams and only returns recognized fields. The host registration conflict and missing key remained visible together. The test did not alter either.

Model discovery tests use local files and a synthetic stdio client. Retry tests use simulated workers, a Git fixture, concurrent confirmations, lost responses and drift before confirmation and before supervisor dispatch. Charged retries were skipped. A separate [synthetic review experiment](REVIEW-TRIALS.md) covers #10.

## Google login follow-up to #3

On the same Mac, a separate authorized session used the Google-signed standalone CLI 1.5.32 with a temporary Google login selection. The `agy acp` worker received neither Google nor Gemini API keys. ACP initialized at protocol version 1. In an empty workspace the new session reported `gemini-4-neon` and `thought_level=high` as both available and selected. No prompt or project was sent. This verifies account access to the selectors. Inference and remaining quota were not tested.

The follow-up bundle's local doctor identified the saved Gemini API mode. With `--agy-login google --host codex` it verified the native Google CLI signature and found the login prerequisites and both project grants. The Codex host registration conflict remained. No saved login or registration was changed.

## Coverage and remaining checks

The build under `dist/Roadmap` uses the package default version 0.4.0, arm64, ad hoc signed. Its source is the working tree on `codex/mac-roadmap` based on eb991a0, including the pre-existing Google login changes. The installed 0.4.12 application remains unchanged.

The follow-up Python run passed 270 of 271 tests. Only the Linux relay launcher test was skipped. All 62 Swift tests ran and passed, including the opt-in packaged launch and live geometry tests. Ruff, `git diff --check`, the embedded MCP smoke test, strict code signature verification and the archive checksum passed. The bundled panel and doctor returned matching checks with a minimal PATH. This simulated a desktop launch environment without modifying a running host.

To repeat the checks with this package, use a logged-in session and the local Python environment with Qt installed.

```sh
app="$PWD/dist/Roadmap/Agent Routes.app"
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
TEST_PANEL_UI=1 TEST_APP="$app" swift test --package-path macOS
TEST_PANEL_UI=1 .venv/bin/python macOS/scripts/smoke.py "$app"
codesign --verify --deep --strict "$app"
(cd dist/Roadmap && shasum -a 256 -c AgentRoutes-0.4.0-arm64.zip.sha256)
```

| Issue | Evidence on this Mac | Limits |
| --- | --- | --- |
| [#2](https://github.com/stslex/agent-routes/issues/2) | [Window and live popover tests](../macOS/Tests/AgentRoutesTests/PanelGeometryTests.swift) use the production resize subscription. [Engine recovery](../macOS/Tests/AgentRoutesTests/EngineRecoveryTests.swift) tests disconnects and no write replay. [Package smoke](../macOS/scripts/smoke.py) terminated an isolated panel while a fixture client remained active, then cancelled it through the supervisor. | The system status item was absent from the external accessibility tree. A complete manual Finder walkthrough, reopen after minimize and the visible icon count remain unverified. Early close, repeated reopen and disabled indicator were checked by state tests. The system login item was left untouched. |
| [#3](https://github.com/stslex/agent-routes/issues/3) | From one fresh bundled MCP process identifying as Codex, `routes_diagnose` reported a registration conflict, available CLI, working sandbox, ACP, missing key and both grants present. `routes_preview` blocked the API assignment on that key. The local doctor with `--host codex` agreed. | The existing host registration still points to a different launcher. The saved integration remains in Gemini API mode. See the separate Google login check below. |
| [#4](https://github.com/stslex/agent-routes/issues/4) and [#5](https://github.com/stslex/agent-routes/issues/5) | [Shared model choices](../tests/fixtures/model-choices.json) cover duplicate captions, a long nested ID, source and supported effort. Swift picker state and Qt tests exercise stale replies, explicit effort changes and round trips. Qt tested End and Tab at 870 × 540. | SwiftUI keyboard navigation within the model menu was not manually checked. Linux and Nix were not run on this Mac. |
| [#6](https://github.com/stslex/agent-routes/issues/6) | Synthetic examples above, Qt inspector tests, accessible labels and AppKit layout checks. | No full VoiceOver walkthrough or physical second display. |
| [#7](https://github.com/stslex/agent-routes/issues/7) and [#8](https://github.com/stslex/agent-routes/issues/8) | [Identity](../tests/test_identity.py) and [retry](../tests/test_retry.py) tests cover raw file changes despite identical Git trees, changed base, equal-length diffs, roles, grants, failure during enqueue and duplicate confirmations. The bundled MCP also ran a two-reviewer failure and confirmed one child twice. The original incomplete review was unchanged. | A keyring login without a verifiable account cannot be retried. API-key contents are deliberately excluded from identity checks. |

Both independent reviewers returned complete structured reports. Hermes via Codex and Codex both identified the account pin, reservation recovery, database login labels, phase override, Qt route checks, interpreter selection and inspector refresh issues. Hermes also identified the normalized-file mismatch, credential reads during discovery, old catalog compatibility, exact ID and effort differences, and the original geometry test bypass. Codex also found missing ACP selectors, Qt effort mutation and Linux login presentation. The fixes were checked locally. The model discovery implementation itself was completed by the coordinator after the Hermes implementation request failed.

## Follow-up review

The Codex implementation worker supplied the macOS login picker. The Hermes implementation worker using ChatGPT stopped without a patch, so the coordinator completed the CLI diagnostics. Both independent reviewers returned full reports. Hermes and Codex both identified missing signature diagnostics, stale login information in the sheet and a retry that could re-enable profile skills. Hermes flagged misleading advice for restricted projects. Codex identified an overlapping Python environment that could expose profile files. Local regression checks covered the fixes. This Mac's Hermes runtime paths did not overlap the profile or its skills.

## Three reviewers sharing two slots

On 18 December 2026 a temporary route on the Mac above used the packaged MCP server at `915b303` for one read-only review of the changes since `eb991a0`. All three reviewers received the same filtered 490,905-byte diff. Hermes and Codex used the Codex login. Antigravity used Google login through `agy acp`. The table shows seconds since the run was created, using supervisor events.

| Seconds | Observation |
| ---: | --- |
| 0.501–0.502 | Hermes and Codex entered preparation. MCP status subsequently showed both working with Antigravity queued. |
| 307.131 | Hermes finished. |
| 307.133 | Antigravity entered preparation, taking the free slot while Codex was still working. |
| 312.838 | Antigravity confirmed `gemini-4-neon` and high effort through ACP. |
| 312.890 | Codex finished. MCP kept both completed reports locked until the last reviewer stopped. |
| 1,037.371 | Antigravity finished. MCP unlocked three valid reports with the same snapshot and marked the review complete. |

The old status item counted all three live workers. The [AppKit test](../macOS/Tests/AgentRoutesTests/PanelGeometryTests.swift) now checks the actual button, tooltip and accessibility label with two running and one queued. At 1512 × 948 pt of visible screen space, all controls fit with 0, 1, 3 and 6 rows. The three-row content measured 350 × 368 pt. A separate local AppKit fixture sent clicks to the queued row and the gear. They selected Antigravity in Activity and requested Settings respectively. The [Qt test](../tests/test_desktop.py) covers the tray count, tooltip, group heading and queued cancellation. The README images use synthetic data.

Hermes and Codex each reported eight findings. Antigravity reported six. All three flagged the ordering of running and queued workers. Hermes and Codex also found ambiguous worker labels, delayed cancellation during model discovery and retry reservation failures. Codex and Antigravity identified retries blocked by a change to the concurrency limit alone. The real run exercised the pre-fix version. Regression checks use local fixtures so they can be repeated without sending code to providers.

- [Queue tests](../tests/test_queue.py) cover registration during lock contention, a surviving legacy supervisor, late startup, cancellation during preparation and a live sibling using the same integration.
- [Mac worker tests](../tests/test_mac_workers.py) use a client that ignores graceful shutdown and keeps its output pipe open. The process group must exit before the next assignment.
- [Retry tests](../tests/test_retry.py) exercise failed launches, both sides of the race between supervisor startup and replay, and limit changes before and after confirmation.
- [Engine tests](../macOS/Tests/AgentRoutesTests/EngineRecoveryTests.swift) hold a model query open until the primary panel process sends a stop. The [Qt inspector test](../tests/test_desktop.py) opens the only successful report in a 64-worker review with 63 missing reports.

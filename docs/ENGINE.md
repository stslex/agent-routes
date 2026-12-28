# Engine internals and verification

The workspace uses Rust 2024. The public executable is `agent-routes`. All tool requests use local stdio. The desktop speaks a separate versioned JSON-lines protocol and has no dispatch method.

| Area | Crates and responsibilities |
| --- | --- |
| Domain and catalog | `core` defines IDs, schema and atomic writes. `catalog` imports 0.x, manages commands and edits recognized client configurations. `workflows` validates references, joins and participants. |
| Execution | `runtime` owns invocations, previews, isolation inputs, decisions and retry chains. Each dispatch spawns a supervisor with a private immutable job description. `storage` persists receipts, run metadata, job state, events and local marks in SQLite WAL. |
| Boundaries | `workspace` builds manifests and filtered Git diffs, stages bytes and checks postimages. `sandbox` sets up Bubblewrap or the macOS process guard. `providers` implements CLI adapters, ACP and a restricted provider relay. |
| Interfaces | `mcp` exposes rmcp tools. `desktop-api` handles catalog revisions and monitoring. `insights` reads usage, review data and evidence. `cli` assembles these paths. |

## Storage and trust

Catalog and migration files live in `$XDG_CONFIG_HOME/agent-routes`. Private jobs, results and `history.sqlite3` live under `$XDG_STATE_HOME/agent-routes/v2`. Default roots are `~/.config` and `~/.local/state`. The local user can inspect all jobs. Keep both directories private. The old `runs` directory is read for historical display. Generated commands live under `~/.agents/skills`.

A start receipt binds a connection, request key and fingerprint. The supervisor rechecks the catalog, recipient and workspace at execution. It never writes directly into the source folder. The queue checks shared limits and overlapping paths under a SQLite write transaction. Lost supervisors become interrupted after reconciliation. No automatic replay occurs. A retry can incur a new charge.

The engine probes the OS sandbox before reserving worker calls. Each preview records the actual target and a fingerprint of locally resolved provider material. The worker checks the same material it will launch with. The fingerprint is a change detector. It cannot prove the identity of a remote model. Codex model discovery respects local visibility and known reasoning levels. OpenCode reads JSON or JSONC and consults the active CLI account when a client database is present. It refuses to use an older credentials file if that lookup fails.

Acceptance is recorded once per original selection, including its retry chain. SQLite saves the chosen attempt and closes the selection in one transaction. Repeating an earlier graph step invalidates decisions that depend on the old run. The read scope and patch paths are recorded separately. For a comparison the caller must select distinct completed alternatives and a model independent of their authors.

The lead supplies concrete tasks. A user-approved connection may communicate with its provider. Reviewers receive a structured response contract, and nonconforming text is marked unstructured. Worker text and patches are untrusted. A caller can still disclose information in a task it writes, so scope controls on staged files do not sanitize prompts.

The local relay authenticates a short-lived token before reading an upload. It accepts chunked HTTP/1 requests and limits the body to 32 MiB. Hermes Codex login receives that token in a private read-only profile. The configured Responses effort overrides the client value, and the default leaves the choice to the service. Linux waits for the private loopback listener before launching the client.

On macOS, the managed Hermes launcher can require a second script and a shared gateway. For this layout the engine resolves the active virtual environment from the installation manifest and starts one turn with the installed Hermes `AIAgent` in isolated Python mode. This uses the private worker profile and the same model relay. The sandbox grants read access to that Python runtime, environment and Hermes source modules. It does not expose the user’s Hermes home or connect to a running gateway. Other Hermes clients keep using ACP. If the managed environment cannot be verified, repair or update Hermes before retrying.

For a Codex worker on macOS, the app also checks the bundled Codex CLI locations. The Darwin adapter supplies a private Rust file server inside the staged workspace. Read operations are paged and the implementation tool accepts only selected patch paths.

Codex keeps the last nonblank completed message. OpenCode separates complete text parts with line breaks and sums token counts across steps, including cache reads and writes. Empty messages cannot replace an earlier answer. A CLI run with no substantive text fails. For ACP and OpenCode reviews the engine can recover a structured final answer after tool use.

Finding decisions must identify an actual finding from a completed worker. The CLI and both desktops use the same validation before changing a mark.

## Local inspection

~~~sh
agent-routes status
agent-routes status RUN
agent-routes findings RUN 1
agent-routes analytics --json
agent-routes quota INTEGRATION
agent-routes quota INTEGRATION --refresh
agent-routes coordinate propose --input openspec/specs/example/spec.md
agent-routes coordinate define --run RUN --json '{"criteria":[{"id":"case","text":"Test passes","tests":["Example.test"]}]}'
agent-routes coordinate import-report --run RUN --input results.xml
agent-routes coordinate delivery --run RUN
~~~

The optional `quota --refresh` command applies only to integrations using a Codex account. It queries the local Codex app-server. The read path uses cached windows keyed to the subscription, with a five-minute freshness period. Unknown usage or prices remain unknown. JUnit and CTRF imports store report hashes and named results. OpenSpec proposals are read-only. Criteria are versioned per run. Test results are observations of imported files. They cannot establish that the current tree passed or that the lead integrated every change.

## Test boundaries

See the [issue 38 coverage matrix](VERIFICATION-38.md) for individual requirements and the limits of automated checks.

- Rust tests cover subtree diffs, symlinks, postimages, graphs, aliases, structured findings, quota parsing and test report interpretation.
- `tests/contracts/test_engine.py` drives real MCP subprocesses with synthetic homes, login files and offline executables. Set `AR_ISOLATION_TEST=1` on a machine capable of starting the platform sandbox. The ordinary Nix build environment skips the nested isolation cases.
- `tests/contracts/panel.py` needs a Qt build configured with `-DAR_PANEL_TEST=ON`. It uses disposable history and two 100-participant catalogs. The production target omits the test driver.
- On macOS, run the Swift tests and the extracted-app check in the [macOS workflow](../.github/workflows/macos.yml). Linux can parse the Swift source and test value documents, but cannot exercise SwiftUI or Apple sandbox services.
- The [legacy snapshot](../tests/legacy) is for differential checks against 0.x. From that directory with the original test dependencies installed run `python3 -B -m unittest discover -s tests`. These tests describe the old behavior and are separate from v2 coverage.

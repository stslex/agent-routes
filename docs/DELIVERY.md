# Verify a workflow locally

Use an approved Codex workflow at the canonical Git root. Coordination remains optional. Codex plans, integrates and inspects the result. A local host check runs with **your own privileges**. Read the command and build scripts first. Workers and MCP have no command runner for this feature.

## A small change without OpenSpec

Start with the [manual policy](COORDINATION.md#manual-workflow) for `small-fix`. Before work starts, open **Routes → Workflow → Runs**, enter `small-fix` and choose **Open delivery**. **Add criterion** records the original intent and a stable ID. Enter one or more task IDs. Choose **Host inspection** for an explicit human check, or **All checks** for a test or review. Leave the task list empty for a requirement the plan missed. These controls are shared by Qt Quick and SwiftUI.

The equivalent local command replaces the workflow's requirements. Omitted criteria remain visible as removals.

```sh
agent-routes coordinate define --workflow small-fix --json - <<'JSON'
{
  "requirements": {
    "intent": "Correct the guide and preserve the exported format.",
    "criteria": [
      {"id":"guide","text":"The changed lines have no whitespace errors.",
       "tasks":["edit"],"checks":[{"name":"whitespace"}]},
      {"id":"examples","text":"The example is understandable.",
       "tasks":["edit"],"condition":"host"},
      {"id":"compat","text":"The previous export still loads."}
    ]
  }
}
JSON
```

Ask Codex to use the approved workflow and reserve self task `edit` with `routes_preview` and `routes_start`. Inspect the edit and record `ready`, then `accepted` with `routes_decide`. Run the following in the root. The CLI passes the arguments after `--` directly to the executable.

```sh
agent-routes coordinate verify --workflow small-fix --check whitespace \
  --environment local -- git diff --check HEAD
agent-routes coordinate delivery --workflow small-fix
```

Inspect the tree ID and evidence before choosing **Confirm** inside the two covered rows. The third row is still `uncovered`. Add the missing task and check or record a specific exception with its reason. Exceptions are separate from passed checks. The final state is `accepted_with_exceptions` when every remaining obligation is satisfied. An empty or entirely optional set cannot produce a confirmed result.

For CLI decisions, copy the current top-level `proof` after inspecting the summary. A stale proof is refused. Omitting `criterion` with `accept` confirms all rows awaiting host judgment. An exception always needs a single ID and a reason.

```sh
agent-routes coordinate decision --workflow small-fix \
  --json '{"proof":"REVIEWED_PROOF","action":"accept","criterion":"guide"}'
agent-routes coordinate history --workflow small-fix
```

Use **Mark removed** to keep a record of the requirement and **Restore** to revise it. Choose **Edit** or repeat `define` to revise mappings. History includes the previous and proposed text, bindings, source and version. Keep the same ID when renaming a requirement. Recheck changed coverage. Importing an old file through `coordinate import-report` with the same report options is explicitly unverified. It cannot replace a command observation. A worker message cannot confirm a test. Use `routes_delivery(project, workflow)` for the short read-only MCP view and add `criterion` for one row's checks. Only the local application exposes the full ledger and decisions.

## Android and KMP with OpenSpec

Suppose the Android application consumes a shared KMP preference and has `testDebugUnitTest` and `testReleaseUnitTest` tasks. Adjust the module, test selector and JDK to the actual project. Bind a graph with one implementation `settings`, required full-team review `audit` and an optional follow-up. Put `settings` in both the review's dependencies and its review reference. For three reviewers and one implementation allow at least seven launches to cover a second full review. Configure each integration and role under **Policy** before approving. Keep personal and work accounts separate.

Read a baseline and a change without installing OpenSpec or editing its files.

```sh
agent-routes coordinate spec --workflow prefs --json '{"path":"openspec/specs/settings/spec.md"}'
agent-routes coordinate spec --workflow prefs \
  --json '{"path":"openspec/changes/keep-settings/specs/settings/spec.md"}'
```

The [OpenSpec requirement and scenario format](https://github.com/Fission-AI/OpenSpec/blob/main/docs/concepts.md) uses third-level requirement and fourth-level scenario headings. The adapter returns proposals, including scenario names and bodies. Inspect ADDED, MODIFIED, REMOVED and RENAMED operations, including FROM and TO pairs. Resolve duplicate titles, incomplete renames and changed IDs yourself. The adapter never applies deltas. For a removal, omit the old ID from the next definition and acknowledge the removal explicitly. To keep a spec link, include the proposal's `source` and `spec_hash` in the criterion. A changed file makes that coverage stale.

For example, after reviewing the first change proposal, copy its exact `spec_hash` into `SPEC_HASH`. The two selectors below are independent even though the test is the same. Use the actual Gradle XML classname and name, including any method suffixes.

```sh
agent-routes coordinate define --workflow prefs --json - <<'JSON'
{"requirements":{"intent":"Preserve settings after an app upgrade.","criteria":[
  {"id":"keeps-value","text":"Loading the previous format preserves the selected unit.",
   "source":"openspec/changes/keep-settings/specs/settings/spec.md","spec_hash":"SPEC_HASH",
   "tasks":["settings"],"reviews":["audit"],
   "checks":[
     {"name":"unit","variant":"debug","test":"example.SettingsTest.keepsValue"},
     {"name":"unit","variant":"release","test":"example.SettingsTest.keepsValue"}
   ]}
]}}
JSON
```

1. Record the original commit from the implementation preview. After the worker finishes, inspect the patch from `routes_result`. Run `git apply --check "$PATCH"` and inspect the diff before applying it with `git apply "$PATCH"`. Integrate other approved changes and resolve conflicts locally. Accept the implementation with its exact handle, owner and generation. This unlocks the review while keeping the final gate pending.
2. Run each variant on the integrated tree. Build output should stay in excluded directories. Include `local.properties` only if present and relevant, and declare other significant inputs explicitly. Use a fresh output directory or remove old generated test output through the project's normal clean task before invoking the wrapper when reruns produce identical bytes.

```sh
agent-routes coordinate verify --workflow prefs --check unit --variant debug \
  --environment jdk21 --input local.properties --env ANDROID_SDK_ROOT \
  --junit app/build/test-results/testDebugUnitTest -- ./gradlew :app:testDebugUnitTest --rerun-tasks
agent-routes coordinate verify --workflow prefs --check unit --variant release \
  --environment jdk21 --input local.properties --env ANDROID_SDK_ROOT \
  --junit app/build/test-results/testReleaseUnitTest -- ./gradlew :app:testReleaseUnitTest --rerun-tasks
```

3. Preview `audit` against the original implementation base with all required members, roles, models and efforts. Omit `members`. Start with a new request ID. Inspect every report after the group finishes. A valid empty array means no findings. A malformed report even beyond item 20 blocks acceptance. Reject the attempt and use **Allow retry** in Runs before previewing a corrected team. Process completion, report validity, blocking findings and the host's decision are separate.
4. A confirmed problem still needs a fix. High and critical findings also block while unchecked. After applying the fix use `coordinate resolve-finding --workflow prefs --json '{"handle":"HANDLE","generation":1,"finding":"WORKER/ID","reason":"Added migration guard"}'`. Use the exact blocker identifier from `delivery` or `coordinate show`. Recheck the fix with another full review. Classify false positives in the existing finding inspector. Never count duplicates as independent verification.
5. Accept the current review with `routes_decide`. Open the delivery again and inspect and confirm the covered rows. After a later edit the previous acceptance remains in history. Current tests show `tree_changed`, and the implementation shows `review_due`. Repeat both variants. In Runs choose **Allow new review** or use the following local action.

```sh
agent-routes coordinate renew-review --workflow prefs --json '{"handle":"HANDLE","generation":1}'
agent-routes coordinate delivery --workflow prefs
```

6. Request a fresh preview of the same review task, passing the original commit as the base, and use a **new** request ID. The old ID still returns the earlier receipt. The new review links back to generation 1 and the original implementation. Repeat the inspection and explicit decisions. Do not redispatch implementation. On call exhaustion, revisit the budget and revalidate in a new authorized workflow. There is no automatic merge, push or PR action.

## Evidence limits

- Each check records the actor, command digest, variant, environment label, hashes of named inputs and environment values, exit code, times and test outcomes. Additional files use repository-relative paths. The current snapshot includes HEAD, tracked and non-ignored untracked bytes, executable bits and exclusions. `JAVA_HOME` and `ANDROID_HOME` values are included by default. Use `--env NAME` and `--input FILE` repeatedly. Use a different check name or variant for distinct parameter sets. A command without reports establishes only its own exit result.
- `--junit` accepts a file or a directory of immediate `TEST-*.xml` files. [Gradle merged reruns](https://docs.gradle.org/current/userguide/java_testing.html#sec:java_test_reporting) with flaky failures remain incomplete. `--ctrf build/ctrf.json` reads [CTRF tests](https://ctrf.io/docs/specification/test) and cross-checks the [summary](https://ctrf.io/docs/specification/summary). Use a suite-qualified test ID. Skipped, pending, other, flaky, missing and contradictory results cannot establish a clean run. Reports are limited to 4 MiB each, 16 MiB total, 512 files, 20,000 distinct cases and 32 nesting levels.
- The wrapper ignores unchanged bytes at the same path. It rejects links and refuses concurrent local report writers. Use `--request-id` for a retry of the same recording request. A new execution needs a new ID. An interrupted or unfinished run cannot be hidden behind a previous success. Standard streams and full reports are not copied to the ledger.
- This is local evidence from a trusted host. It cannot detect a malicious command fabricating reports, a file changing and reverting between observations, undeclared toolchains, remote services or external writers. Inspect the selected command, outputs and scope. No chat transcript is needed. Keep credentials and logs out of names, tests, criteria and reasons.

## Cached account limits and preview advice

Choose **Refresh quota** under a permitted ChatGPT integration in Graph or Policy, or run `agent-routes coordinate quota-refresh --json '{"integration":"implementation"}'`. This explicit action uses the [Codex App Server rate limits method](https://developers.openai.com/codex/app-server/) with a temporary home. It sends no project, inference prompt or credit spending request. The adapter requires an account ID matching the file login. A missing or ambiguous identity yields unknown. On macOS Codex and Hermes using the same login share one account reading. Separate buckets and primary and secondary windows stay separate. A five-minute TTL, a passed reset or a failed refresh marks observations stale. Only a fresh full window triggers an exhaustion warning.

Opening the catalog, checking a plan or previewing work reads cached values only. Include the required review in your budget. Keep concurrency slots, reserved launches, tokens, estimated cost and the measured `quota_used_pp` delta separate. Corporate and API budgets without a verified source show unknown. A managed preview may suggest deeper checking when writes touch access controls, required criteria lack coverage or findings remain open. The recommendation lists only selectable effort levels. Changing the actual selection requires a new preview. Manual review still needs a user request.

## Offline verification

From a checkout with the project dependencies, run the disposable Git, CLI and fake app-server scenarios below. The first command runs the complete example with isolated HOME and XDG directories. It reads a simulated shared quota, applies a generated patch with Git, runs a local test, accepts a team review, edits the file and verifies the second generation. Each test owns its fixtures. The stdio test launches a real MCP server twice and the Qt test uses the real editor bridge. No live login or project grant is required.

```sh
PYTHONPATH="$PWD" python tests/offline_delivery.py
python -m unittest discover -s tests -p test_delivery.py -v
python -m unittest discover -s tests -p test_quota.py -v
python -m unittest discover -s tests -p test_advice.py -v
python -m unittest discover -s tests -p test_coordination.py -v
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software python -m unittest discover -s tests -p test_desktop.py -k workflow
```

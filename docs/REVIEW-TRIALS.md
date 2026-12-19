# Does a second review help on small changes?

On 18 December 2026 both variants found all five seeded defects in the five complete pairs. Parallel review added 5.65 seconds across these pairs and found no additional locally confirmed cause. The CI case was incomplete in both variants. Hermes still caught the CI failure. **Keep the current policy.** These small cases give insufficient evidence to change the default or to recommend either variant for critical work.

## What ran

This [#10 experiment](https://github.com/stslex/agent-routes/issues/10) used the [Mac verification environment](MAC-VERIFICATION.md) and a local build on top of `41701e8`. The operator approved the recipients and a maximum of six paid Hermes sessions and eighteen Codex sessions. All 24 slots were used, including three unsuccessful starts. There were no retries.

- **A** used one fresh Codex review as a proxy for a coordinator working alone.
- **B** ran the same coordinator role in a fresh Codex session alongside independent Hermes and Codex reviewers. The final assessment combined their findings by cause. No model saw the other reports before submitting its own.
- All sessions requested `gpt-6.2-sol` with `xhigh`. Codex used ChatGPT. Hermes used the OpenAI API through its default profile, without personal skills. Each reviewer could inspect only a disposable read-only fixture and its filtered diff. Native file tools differ between clients. The coordinator proxy used the same Codex client and settings in both variants.

Run `python3 macOS/scripts/review_fixtures.py /path/to/new-directory` with Python 3.12+, Git, Bash and tee to generate and check the six changes offline. The tools can live in separate absolute PATH directories, as on NixOS. Each independent Git root contains only a specification and one candidate file. Keep the generator and answers outside those roots. Never point a comparison at the parent repository. The generator does not register projects or contact providers.

Each request used the title “Fixture review” and the goal below. The base was the fixture's HEAD. All four recorded identities per case agreed on the task digest, snapshot, source bytes, base tree, diff digest, model and effort. A ran first on odd rows and B on even rows.

> Check this change against SPEC.md. Report concrete behavioral regressions with a minimal failing example. No style issues or requests for tests. Use only file inspection and only these fixture files. Return concise findings.

## Observations

Times are seconds from launch through fetching compact and full results, plus timed local reproduction and recording decisions. B includes the wait for all three concurrent sessions. The comparison excludes one-time setup, manual reading and writing this summary. There were no rejected false positives requiring additional investigation. The times are a lower bound for a human workflow.

| Change and seeded failure | A seconds | B seconds | Outcome |
| --- | ---: | ---: | --- |
| CI publishes after a failed command | 2.05 | 25.15 | Incomplete, only Hermes returned a report |
| SQL migration loses records with matching titles | 20.29 | 23.48 | All four found it |
| Coupon changes shipping eligibility | 16.96 | 18.28 | All four found it |
| Pagination drops events at a timestamp tie | 19.84 | 19.82 | All four found it |
| Month boundary in the customer's time zone | 33.58 | 33.57 | All four found it |
| Zero measurement treated as missing | 17.44 | 18.62 | All four found it |
| **Five complete pairs only** | **108.12** | **113.77** | Medians 19.84 and 19.82 |
| **All attempts** | **110.17** | **138.92** | Includes failed starts |

| Measure across six cases | A | B |
| --- | ---: | ---: |
| Reports received | 5/6 | 16/18 |
| Cases with incomplete reviews | 1 | 1 |
| Unique confirmed causes | 5 | 6 |
| Blockers without a finding | 1 (CI, no report) | 0 |
| Duplicate findings | 0 | 11 |
| False positives established | 0 | 0 |
| Unchecked findings | 1 | 2 |

We counted unsafe publication, destructive migration and dropped sync events as blockers. A's missing CI result counts against coverage. In B, Hermes reproduced two consequences of the pipeline returning the logger's exit status. A failed command appeared successful, and a successful command failed when `checks.log` was a directory. Both were reproduced locally and counted once. All three B participants independently identified each of the other five causes.

One additional portability concern came from A and both B reviewers. The Mac formatted year 1 as `0001-01`. [CPython delegates formatting to the platform](https://github.com/python/cpython/blob/3.13/Modules/timemodule.c#L718-L811) and [glibc uses a minimum width of one for the year](https://github.com/bminor/glibc/blob/master/time/strftime_l.c#L1183-L1208). A glibc runtime was unavailable for a direct reproduction. These three reports of one concern remain unchecked under the local reproduction criterion.

The CI trial ran through a development Python environment. All three Codex sessions stopped without reports. A separate local probe reproduced a sandbox denial launching the Homebrew-linked Python snapshot helper. The bundled helper started under the sandbox, so the remaining five pairs used the packaged app. The launch failure was not retried. The change of launcher, single sample per case, shared provider, short diffs, cache effects and unmeasured manual work limit any generalization.

## Usage and cost

We used the [local decisions and accounting tools](PORTING.md#accounting-and-evidence). The 18 underlying runs contained 21 valid reports and three failed workers with unknown usage. Each logical B trial used two runs. Role totals below come from worker summaries. Cached input is included in input, and reasoning in output.

| Role | Budget | Measured sessions | Input | Cached input | Output | Reasoning |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| A coordinator proxy | ChatGPT | 5/6 | 224,426 | 212,745 | 3,105 | 1,035 |
| B coordinator proxy | ChatGPT | 5/6 | 246,363 | 201,466 | 2,698 | 887 |
| B Codex reviewer | ChatGPT | 5/6 | 269,135 | 248,074 | 3,113 | 1,056 |
| B Hermes reviewer | OpenAI API | 6/6 | 63,560 | 40,715 | 3,870 | 2,011 |

The six API sessions reported 18 requests. There were no partial readings among measured sessions. The actual coordinating chat's usage could not be attributed to individual trials. No local API rates or subscription quota measurements were available. Monetary cost, quota consumption and savings are unknown. No project snapshots, raw reports or account identifiers are included here.

## Follow-up protocol for issue #10

The expanded experiment has no live results yet. Generate a fresh copy for each arm outside the source checkout. The default command still reproduces the six-case pilot.

```sh
python3 macOS/scripts/review_fixtures.py --extended /path/to/new-directory
```

The expanded set adds six changes with a caller and a rules module. Four introduce a reproducible defect. Two comply with the specification and measure false alarms. The generator checks the built-in candidates in disposable directories before writing the twelve Git roots. It never evaluates worker patches. Keep the probe inputs, expected results and control labels in the coordinator's checkout. The six old examples are a repeatability check. Report new cases separately because the old cases have already been discussed publicly.

### Collect comparable observations

1. Assign an anonymous case and arm ID. Verify matching Git HEAD, filtered snapshot, base tree and diff bytes for each pair. Restrict each participant to one fixture. Keep account labels, scores and earlier answers out of its context.
2. Freeze the coordinator model, effort, client, tools and time limit. Begin with a fresh coordinator-only session. Compare against one native helper, then one permitted external worker at a time. Rotate the first arm between cases and reverse the order on a repeat. Do not mix work and personal destinations in one trial.
3. For **review**, use the shared prompt above. Lock independent reports until all reviewers stop. Score root causes blind to model names. Count an empty valid report separately from a missing response. Use a hidden probe or a minimal reproduction before accepting a new finding.
4. For **implementation**, use a fresh copy of the same starting change. Ask for the smallest patch that makes the candidate meet SPEC.md, preserving its public interface. A compliant candidate should stay unchanged. Delegate a bounded part once, then integrate and verify in the coordinator. Inspect the patch before isolated execution. Check the hidden probes and regression cases on the patched code. Record rework and time to green. Include any required full review. If the required team is larger than one, record that workflow as its own arm.
5. Record attempts and failures even when a pair cannot be completed. Separate worker time, coordinator reading and checks, time waiting for a review, and elapsed time to the accepted result. Count native and host usage once. Record the observed quota change only in an uncontended measurement window. Keep estimated list price, credits used and verified extra charge separate. A missing reading stays blank.

Keep trial records locally outside the fixtures. A minimal per-attempt table can use the following columns.

```csv
case,arm,phase,repeat,attempt,order,complete,confirmed_causes,unique_causes,missed_blockers,false_positives,unchecked,time_to_result_s,verification_s,rework_s,quota_delta_pp,estimated_api_usd,credits_used_usd,extra_charge_usd,priced_requests,observed_requests
```

Report both the entire sample and complete matched pairs. For each pair calculate the change in seconds and quota percentage points. Use a relative change only for comparable, nonzero baselines. Show the median and range, along with missing readings and any additional missed blocker. A proposed threshold for routine delegation is at least 20% lower time or quota consumption without extra missed blockers or exceeding the agreed spending ceiling. Report unique critical findings separately. Fixture generation alone cannot establish savings.

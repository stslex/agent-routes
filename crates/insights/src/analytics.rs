use anyhow::{Result, ensure};
use ar_core::*;

const HISTORY_LIMIT: usize = 100_000;
// The storage adapter has already normalized legacy model, provider and budget
// into the recipient and converted creation timestamps to milliseconds.
type Label = for<'a> fn(&'a Value, &'a Value) -> &'a Value;
const DIMENSIONS: [(&str, Label); 10] = [
    ("command", |r, _| &r["command_id"]),
    ("lead", |r, _| &r["host"]),
    ("step", |r, _| &r["step"]),
    ("participant", |_, w| &w["participant_id"]),
    ("integration", |_, w| &w["integration"]),
    ("model", |_, w| &w["recipient"]["model"]),
    ("funding", |_, w| &w["recipient"]["funding"]),
    ("workspace", |r, _| &r["workspace"]),
    ("workflow", |r, _| &r["workflow"]),
    ("provider", |_, w| &w["recipient"]["provider"]),
];

#[derive(Default)]
struct Period {
    since: Option<i64>,
    until: Option<i64>,
}

impl Period {
    fn contains(&self, run: &Value) -> bool {
        let when = run["created"].as_i64();
        self.since
            .is_none_or(|start| when.is_some_and(|t| t >= start))
            && self.until.is_none_or(|end| when.is_some_and(|t| t < end))
    }
}

// Keep the original CLI and desktop summaries small. Only the usage page
// requests per-group counters and the optional half-open creation interval.
pub fn analytics() -> Result<Value> {
    Ok(summarize(ar_storage::history(HISTORY_LIMIT)?, None))
}

pub fn analytics_details(since: Option<i64>, until: Option<i64>) -> Result<Value> {
    if let (Some(start), Some(end)) = (since, until) {
        ensure!(start < end, "invalid usage period");
    }
    Ok(summarize(
        ar_storage::history(HISTORY_LIMIT + 1)?,
        Some(Period { since, until }),
    ))
}

fn read_usage(run: &Value, worker: &Value, index: usize) -> Value {
    if run["legacy"] == true {
        return worker["tokens"].clone();
    }
    // Never open a result before the same release point as result().
    if !super::result_released(run, worker) {
        return Value::Null;
    }
    run["run_id"]
        .as_str()
        .and_then(|id| ar_storage::job(id, index + 1).ok())
        .and_then(|job| read(&job.join("result.json")).ok())
        .and_then(|mut result| result.get_mut("usage").map(Value::take))
        .unwrap_or_default()
}

// Preserve the provider's key names but take at most one valid reading per
// direction per call. Other calls may use different aliases in the same group.
fn counter_key(sample: &Value, keys: [&'static str; 3]) -> Option<&'static str> {
    keys.into_iter().find(|key| sample[*key].is_u64())
}

fn measurements(mut sample: Value, legacy: Option<&Value>) -> (Value, bool) {
    let mut partial = sample["partial"] == true;
    if let Some(worker) = legacy {
        partial |= matches!(
            worker["state"].as_str(),
            Some("failed" | "cancelled" | "interrupted")
        );
        // 0.x saved ACP context updates alongside the turn-based token summary.
        // Both belong to the same worker, even if only one was reported.
        if worker["usage"].is_object() {
            if !sample.is_object() {
                sample = json!({});
            }
            for key in ["used", "size"] {
                if !sample[key].is_u64() && worker["usage"][key].is_u64() {
                    sample[key] = worker["usage"][key].clone();
                }
            }
        }
    }
    let input = counter_key(&sample, ["input", "input_tokens", "prompt_tokens"]);
    let output = counter_key(&sample, ["output", "output_tokens", "completion_tokens"]);
    let Some(fields) = sample.as_object_mut() else {
        return (Value::Null, false);
    };
    fields.retain(|name, value| match name.as_str() {
        "cache" => value["read"].is_u64() || value["write"].is_u64(),
        "reasoning"
        | "total"
        | "used"
        | "size"
        | "cached_input_tokens"
        | "reasoning_output_tokens"
        | "reasoning_tokens"
        | "total_tokens"
        | "cache_read_input_tokens"
        | "cache_creation_input_tokens" => value.is_u64(),
        key => Some(key) == input || Some(key) == output,
    });
    // A turn count or partial flag alone does not establish an observation.
    if fields.is_empty() {
        (Value::Null, false)
    } else {
        (sample, partial || input.is_none() || output.is_none())
    }
}

#[derive(Default)]
struct Bucket {
    workers: u64,
    observed_workers: u64,
    usage: Value,
}

impl Bucket {
    fn record(&mut self, sample: &Value) {
        self.workers += 1;
        if sample.is_object() {
            self.observed_workers += 1;
            add_token_counts(&mut self.usage, sample);
        }
    }

    fn into_value(self) -> Value {
        let usage = if self.usage.is_null() {
            json!({})
        } else {
            self.usage
        };
        json!({"workers": self.workers, "observed_workers": self.observed_workers, "usage": usage})
    }
}

#[derive(Default)]
struct Dimension {
    rows: Map<Bucket>,
    label_bytes: usize,
    truncated: bool,
}

impl Dimension {
    fn record(&mut self, name: &str, sample: &Value) {
        if let Some(bucket) = self.rows.get_mut(name) {
            bucket.record(sample);
            return;
        }
        // Keep a high-cardinality dimension (e.g. workspace) from exceeding
        // the panel's reply budget. Global counts always cover every sample.
        if !name.is_empty()
            && (self.rows.len() >= 2048 || self.label_bytes + name.len() > 256 * 1024)
        {
            self.truncated = true;
            return;
        }
        self.label_bytes += name.len();
        self.rows.entry(name.to_owned()).or_default().record(sample);
    }
}

fn summarize(runs: Vec<Value>, period: Option<Period>) -> Value {
    let detailed = period.is_some();
    let history_truncated = runs.len() > HISTORY_LIMIT;
    let mut total = Bucket::default();
    let mut partial_workers = 0u64;
    let mut groups = Map::<Map<u64>>::new();
    let mut dimensions = DIMENSIONS.map(|(key, label)| (key, label, Dimension::default()));
    let mut count = 0;
    for run in runs.into_iter().take(HISTORY_LIMIT) {
        if period.as_ref().is_some_and(|range| !range.contains(&run)) {
            continue;
        }
        // Detailed reports describe worker calls only. A lead-only step
        // contributes neither usage nor a run to that period's header.
        if detailed
            && !run["workers"]
                .as_array()
                .is_some_and(|workers| workers.iter().any(|worker| worker["lead"] != true))
        {
            continue;
        }
        count += 1;
        for (index, w) in run["workers"].as_array().into_iter().flatten().enumerate() {
            if w["lead"] == true {
                continue;
            }
            let mut sample = read_usage(&run, w, index);
            if detailed {
                let partial;
                (sample, partial) = measurements(sample, (run["legacy"] == true).then_some(w));
                partial_workers += u64::from(partial);
            }
            total.record(&sample);
            for &mut (dimension, label, ref mut buckets) in &mut dimensions {
                let name = label(&run, w).as_str().unwrap_or_default();
                if detailed {
                    buckets.record(name, &sample);
                } else if !name.is_empty()
                    && !matches!(dimension, "workspace" | "workflow" | "provider")
                {
                    *groups
                        .entry(dimension.to_owned())
                        .or_default()
                        .entry(name.to_owned())
                        .or_default() += 1;
                }
            }
        }
    }

    let mut result = total.into_value();
    result["runs"] = json!(count);
    result["estimated_api_usd"] = Value::Null;
    if detailed {
        result["partial_workers"] = json!(partial_workers);
        let mut truncated = Vec::new();
        for (dimension, _, buckets) in dimensions {
            if buckets.truncated {
                truncated.push(dimension);
            }
            let mut rows = vec![];
            for (name, bucket) in buckets.rows {
                if !name.is_empty() {
                    groups
                        .entry(dimension.to_owned())
                        .or_default()
                        .insert(name.clone(), bucket.workers);
                }
                let mut row = bucket.into_value();
                row["name"] = Value::String(name);
                rows.push(row);
            }
            result["breakdown"][dimension] = Value::Array(rows);
        }
        result["history_truncated"] = json!(history_truncated);
        result["truncated"] = json!(history_truncated || !truncated.is_empty());
        result["truncated_dimensions"] = json!(truncated);
    }
    result["groups"] = json!(groups);
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lead_only_steps_do_not_inflate_usage_runs() {
        let run = json!({"legacy":true,"workers":[{"lead":true}]});
        assert_eq!(summarize(vec![run.clone()], None)["runs"], 1);
        assert_eq!(summarize(vec![run], Some(Period::default()))["runs"], 0);
    }

    #[test]
    fn report_preserves_provider_units_and_unknown_coverage() {
        let run = json!({
            "legacy": true, "command_id":"check","workflow":"build","workspace":"/demo",
            "host":"codex","step":"review",
            "workers":[
                {"lead":true, "tokens":{"input":9999}},
                {"integration":"lab","participant_id":"a",
                 "recipient":{"model":"a","provider":"host","funding":"API"},
                 "tokens":{"input":12,"cache":{"read":4},"turns":2}},
                {"recipient":{"model":"a"},"tokens":{"input":1,"cache":{"write":2}}},
                {"recipient":{"model":"b"},"tokens":{"input_tokens":8,"cached_input_tokens":2}},
                {"tokens":{"used":20,"size":128}},
                {"tokens":{"output":0}},
                {"tokens":{"turns":10,"partial":true,"elapsed":5,"cache":{"write":-1}}},
                {"tokens":{}},
                {}
            ]
        });
        let result = summarize(vec![run], Some(Period::default()));
        assert_eq!(result["runs"], 1);
        assert_eq!(result["workers"], 8);
        assert_eq!(result["observed_workers"], 5);
        assert_eq!(result["partial_workers"], 5);
        assert_eq!(
            result["usage"],
            json!({
                "input":13, "output":0, "cache":{"read":4,"write":2},
                "input_tokens":8,"cached_input_tokens":2,"used":20,"size":128
            })
        );
        assert_eq!(result["truncated"], false);
        assert_eq!(result["estimated_api_usd"], Value::Null);
        let rows = &result["breakdown"];
        assert_eq!(
            rows["model"][1],
            json!({
                "name":"a","workers":2,"observed_workers":2,
                "usage":{"input":13,"cache":{"read":4,"write":2}}
            })
        );
        assert_eq!(rows["provider"][1]["name"], "host");
        assert_eq!(rows["integration"][0]["name"], "");
        assert_eq!(rows["integration"][0]["workers"], 7);
        assert_eq!(rows["workspace"][0]["usage"], result["usage"]);
        assert_eq!(rows.as_object().unwrap().len(), 10);
        for groups in rows.as_object().unwrap().values() {
            for field in ["workers", "observed_workers"] {
                let sum: u64 = groups
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|g| g[field].as_u64().unwrap())
                    .sum();
                assert_eq!(result[field], sum);
            }
        }
    }

    #[test]
    fn legacy_context_is_separate_from_tokens_but_counts_as_one_observation() {
        let run = json!({
            "legacy": true, "workers": [
                {"usage":{"used":8,"size":128,"input":100}},
                {"tokens":{"input_tokens":10,"output_tokens":4},"usage":{"used":3,"size":64}},
                {"tokens":{"input":0,"output":0,"partial":true}},
                {"state":"interrupted","tokens":{"input":3,"output":1}},
                {"tokens":{"partial":true},"usage":{"used":-1,"size":"unknown"}}
            ]
        });
        let result = summarize(vec![run.clone()], Some(Period::default()));
        assert_eq!(result["workers"], 5);
        assert_eq!(result["observed_workers"], 4);
        assert_eq!(result["partial_workers"], 3);
        assert_eq!(
            result["usage"],
            json!({
                "used":11,"size":192,"input_tokens":10,"output_tokens":4,"input":3,"output":1
            })
        );
        let row = &result["breakdown"]["model"][0];
        assert_eq!(row["observed_workers"], 4);
        assert_eq!(row["usage"], result["usage"]);

        let original = summarize(vec![run], None);
        assert_eq!(
            original["usage"],
            json!({
                "input_tokens":10,"output_tokens":4,"input":3,"output":1
            })
        );
        assert!(original.get("partial_workers").is_none());
    }

    #[test]
    fn report_keeps_one_valid_alias_per_direction_per_worker() {
        let run = json!({
            "legacy": true, "workers": [
                {"tokens":{"input":0,"input_tokens":50,"prompt_tokens":50,
                           "output":4,"output_tokens":4,"completion_tokens":4}},
                {"tokens":{"input":-1,"input_tokens":2,"prompt_tokens":2,
                           "output_tokens":5,"completion_tokens":5}},
                {"tokens":{"prompt_tokens":3,"completion_tokens":6}}
            ]
        });
        let result = summarize(vec![run.clone()], Some(Period::default()));
        assert_eq!(result["observed_workers"], 3);
        assert_eq!(result["partial_workers"], 0);
        assert_eq!(
            result["usage"],
            json!({
                "input":0,"output":4,"input_tokens":2,"output_tokens":5,
                "prompt_tokens":3,"completion_tokens":6
            })
        );
        assert_eq!(result["breakdown"]["command"][0]["usage"], result["usage"]);
        let original = summarize(vec![run], None);
        assert_eq!(original["usage"]["input_tokens"], 52);
        assert_eq!(original["usage"]["completion_tokens"], 15);
    }

    #[test]
    fn filters_by_creation_time_without_turning_missing_usage_into_zero() {
        let runs = [9, 10, 19, 20].map(|created| {
            json!({
                "created":created, "legacy":true, "workers":[{}]
            })
        });
        let summary = summarize(
            runs.to_vec(),
            Some(Period {
                since: Some(10),
                until: Some(20),
            }),
        );
        assert_eq!(summary["runs"], 2);
        assert_eq!(summary["workers"], 2);
        assert_eq!(summary["partial_workers"], 0);
        assert_eq!(
            summary["breakdown"]["model"][0],
            json!({
                "name":"", "workers":2, "observed_workers":0, "usage":{}
            })
        );
        assert!(analytics_details(Some(11), Some(10)).is_err());
    }

    #[test]
    fn old_summary_has_no_detail_fields_or_new_dimensions() {
        let report = summarize(
            vec![json!({
                "legacy":true,"command_id":"test","workspace":"/demo",
                "workers":[{"tokens":{"input":3,"turns":1},"recipient":{"provider":"x"}}]
            })],
            None,
        );
        assert_eq!(
            report,
            json!({
                "runs":1,"workers":1,"observed_workers":1,"usage":{"input":3},
                "estimated_api_usd":null,"groups":{"command":{"test":1}}
            })
        );
    }

    #[test]
    fn oversized_dimension_does_not_change_totals() {
        let result = summarize(
            vec![json!({
                "legacy":true,"workspace":"z".repeat(256*1024+1),"workers":[{"tokens":{"input":2}}]
            })],
            Some(Period::default()),
        );
        assert_eq!(result["truncated"], true);
        assert_eq!(result["history_truncated"], false);
        assert_eq!(result["truncated_dimensions"], json!(["workspace"]));
        assert_eq!(result["usage"]["input"], 2);
        assert_eq!(result["breakdown"]["command"][0]["usage"]["input"], 2);
    }

    #[test]
    fn independent_usage_waits_for_peer_completion() {
        let mut run = json!({"independent":true,"finished":false});
        let worker = json!({"state":"completed"});
        assert!(!crate::result_released(&run, &worker));
        run["finished"] = json!(true);
        assert!(crate::result_released(&run, &worker));
        assert!(!crate::result_released(&run, &json!({"state":"cancelled"})));
    }
}

//! A multi-workflow is an allowlist. Opening an occurrence never dispatches
//! a worker, pauses another occurrence, or changes the meaning of its previews.
use super::*;

pub(super) fn step_stamp(c: &Catalog, workflow: &str, step: &Step, lead: &str) -> String {
    let exec = flow::execution(c, workflow, step);
    // Display labels and the first persistence of a derived key don't change
    // the work. Resolve the settings behind both direct and routed members.
    let mut targets = Map::new();
    let mut normalize = |members: &mut Vec<Participant>| {
        // Eligibility and fixed effort are specific to this phase and lead.
        // Don't consult spent calls here: accepting a result can happen at the limit.
        members.retain(|member| eligible_for(member, &step.phase, lead));
        for member in members {
            member.name.clear();
            member.effort = fixed_effort(member, &step.phase).cloned();
            member.phase_effort.clear();
            member.phases.clear();
            let id = &member.integration;
            targets.entry(id.clone()).or_insert_with(|| {
                c.targets.get(id).cloned().map(|mut target| {
                    target.name.clear();
                    target
                })
            });
        }
    };
    let mut step = step.clone();
    normalize(&mut step.participants);
    let routes: Vec<_> = step
        .routes
        .iter()
        .map(|id| {
            c.routes.get(id).map(resolved_route).map(|mut route| {
                route.name.clear();
                normalize(&mut route.participants);
                route
            })
        })
        .collect();
    digest((
        &c.workflows[workflow].key,
        step,
        exec.lead,
        exec.skippable,
        routes,
        targets,
    ))
}

#[derive(Serialize, Deserialize)]
pub(super) struct WorkflowCall {
    pub workflow_call_id: String,
    pub workflow: String,
    pub workflow_pass: usize,
    pub workflow_reason: String,
    request_id: Option<String>,
}

impl Request {
    pub(super) fn same_step(&self, other: &Self) -> bool {
        self.workflow == other.workflow
            && self.workflow_call_id == other.workflow_call_id
            && self.step == other.step
    }

    pub(super) fn key(&self, step: &str) -> String {
        if self.workflow_call_id.is_empty() {
            key(&self.workflow, step)
        } else {
            // Neither '@' nor '/' can appear in a workflow or step ID.
            format!("{}@{}/{}", self.workflow, self.workflow_call_id, step)
        }
    }
}

impl Invocation {
    // A join may depend on an obsolete step through an accepted intermediate
    // run, a forwarded result, a retry, or a skip. Visit each run only once.
    pub(super) fn check_step_dependencies(
        &self,
        c: &Catalog,
        graph: &Graph,
        q: &Request,
        deps: &Map<String>,
    ) -> Result<()> {
        let mut pending: Vec<_> = deps.values().map(String::as_str).collect();
        pending.extend(q.inputs.iter().map(|input| input.run_id.as_str()));
        let mut seen = BTreeSet::new();
        while let Some(run) = pending.pop() {
            if !seen.insert(run) {
                continue;
            }
            let plan = self.attempts.get(run).context("unknown attempt")?;
            let prior = &plan.request;
            if graph.kind == "multi" {
                self.check_allowed(c, graph, &prior.workflow)?;
            }
            let entry = c
                .workflows
                .get(&prior.workflow)
                .context("workflow removed")?;
            let node = entry
                .graph
                .nodes
                .iter()
                .find(|n| n.id == prior.step)
                .context("step removed")?;
            let current = step_stamp(c, &prior.workflow, node, &self.model);
            ensure!(
                plan.step_stamp.as_deref() == Some(current.as_str()),
                "workflow step changed, reopen or rerun the step"
            );
            if let Some((parent, _)) = &plan.retry {
                pending.push(parent.as_str());
            }
            if let Some(edges) = plan.info["dependencies"].as_object() {
                for edge in edges.values() {
                    pending.push(edge.as_str().context("missing dependency run")?);
                }
            }
            pending.extend(prior.inputs.iter().map(|input| input.run_id.as_str()));
        }
        Ok(())
    }

    pub(super) fn workflow_entry<'a>(&self, c: &'a Catalog) -> Result<&'a Entry> {
        let (id, entry) = flow::entry(c, &self.command)?;
        ensure!(
            self.command_key.as_ref() == Some(&entry.key)
                && entry.variants.is_empty()
                && if self.allowed.is_empty() {
                    entry.graph.kind == "workflow" && self.sequence == [id]
                } else {
                    entry.graph.kind == "multi"
                },
            "workflow changed, reopen the command"
        );
        flow::check(c, &entry.graph)?;
        Ok(entry)
    }

    pub(super) fn check_allowed(&self, c: &Catalog, graph: &Graph, workflow: &str) -> Result<()> {
        // Removal takes effect immediately. Newly added entries, including
        // deleted and re-created IDs, require a new explicit invocation.
        ensure!(
            graph.kind == "multi"
                && graph.workflows.iter().any(|id| id == workflow)
                && c.workflows
                    .get(workflow)
                    .is_some_and(|entry| self.allowed.get(workflow) == Some(&entry.key)),
            "workflow outside the selected set or no longer available"
        );
        Ok(())
    }

    pub(super) fn workflow_call(&self, id: &str) -> Result<&WorkflowCall> {
        self.workflow_calls
            .iter()
            .find(|call| call.workflow_call_id == id)
            .context("unknown workflow call")
    }

    pub(super) fn call_history(&self) -> Value {
        let mut calls = json!(self.workflow_calls);
        let mut positions = Map::new();
        for (index, call) in self.workflow_calls.iter().enumerate() {
            positions.insert(call.workflow_call_id.clone(), index);
            // Idempotency receipts stay private to the connection.
            calls[index].as_object_mut().unwrap().remove("request_id");
            calls[index]["accepted"] = json!({});
            calls[index]["skipped"] = json!({});
            calls[index]["runs"] = json!([]);
        }
        let mut ordered: Vec<_> = self.attempts.iter().collect();
        ordered.sort_unstable_by_key(|(_, p)| p.info["invocation_index"].as_u64());
        for (id, p) in ordered {
            let q = &p.request;
            let Some(&index) = positions.get(&q.workflow_call_id) else {
                continue;
            };
            let item = &mut calls[index];
            if self.accepted.get(&q.key(&q.step)) == Some(id) {
                item["accepted"][&q.step] = json!(id);
            }
            if q.skip_reason.is_some() && self.current.get(&q.key(&q.step)) == Some(id) {
                item["skipped"][&q.step] = json!(id);
            }
            item["runs"].as_array_mut().unwrap().push(json!({
                "run_id":id, "step":q.step, "attempt":p.info["attempt"], "retry":p.retry,
                "skip_reason":q.skip_reason,
                "invocation_index":p.info["invocation_index"], "workflow_reason":p.info["workflow_reason"],
                "current_batch":self.current.get(&q.key(&q.step)).is_some_and(|origin| p.info["batch_id"] == *origin)
            }));
        }
        calls
    }

    // A comparison can precede acceptance of a winner. Check for two usable
    // patches from distinct slots (including retries), without returning their
    // contents or choosing the inputs that the lead will send to a reviewer.
    fn comparison_inputs(&self, origin: &str) -> Result<Vec<Input>> {
        let db = Db::open()?;
        let mut inputs = vec![];
        // Preview waits for the original batch. An unrelated retry does not
        // prevent the lead from selecting two already completed alternatives.
        if db.status(None, origin)?["finished"] != true {
            return Ok(inputs);
        }
        let mut participants = BTreeSet::new();
        for (run, plan) in &self.attempts {
            if plan.info["batch_id"] != origin {
                continue;
            }
            let status = db.status(None, run)?;
            if !status["decision"].is_null() {
                continue;
            }
            for (i, row) in plan.rows.iter().enumerate() {
                if result(&status, i + 1)
                    .is_ok_and(|v| v["patch"].as_str().is_some_and(usable_material))
                    && participants.insert(field(row, "participant_id")?)
                {
                    inputs.push(Input {
                        run_id: run.clone(),
                        worker: i + 1,
                        source: "patch".into(),
                    });
                    if inputs.len() == 2 {
                        return Ok(inputs);
                    }
                }
            }
        }
        Ok(inputs)
    }

    pub(super) fn ready_after_decision(&self, call: Option<&str>) -> Result<Vec<Value>> {
        if self.local_only || self.command_key.is_none() {
            return Ok(vec![]);
        }
        let c = catalog::load()?;
        if flow::team_policy(&c, flow::entry(&c, &self.command)?.0).is_none() {
            return Ok(vec![]);
        }
        self.dispatch_first(&c, &self.workflow_entry(&c)?.graph, call)
    }

    // Priorities for the selected pass only. Use the same prerequisite checks
    // as preview. Never resolve credentials, reserve calls or start a worker here.
    pub(super) fn dispatch_first(
        &self,
        c: &Catalog,
        command: &Graph,
        selected_call: Option<&str>,
    ) -> Result<Vec<Value>> {
        let mut steps = vec![];
        if self.preview_only
            || self.local_only
            || model_key(&self.model).is_empty()
            || command.calls.is_some_and(|n| self.spent >= n)
        {
            return Ok(steps);
        }
        let workflows = match selected_call {
            Some(id) => std::slice::from_ref(&self.workflow_call(id)?.workflow),
            None => self.sequence.as_slice(),
        };
        let mut optional = vec![];
        for workflow in workflows {
            if command.kind == "multi" && self.check_allowed(c, command, workflow).is_err() {
                continue;
            }
            let graph = &c.workflows[workflow].graph;
            if graph
                .calls
                .is_some_and(|n| self.workflow_calls_used(workflow) >= n as usize)
            {
                continue;
            }
            for node in &graph.nodes {
                let execution = flow::execution(c, workflow, node);
                if execution.lead || (node.phase == "review" && !node.independent) {
                    continue;
                }
                let mut q = Request {
                    workflow: workflow.clone(),
                    workflow_call_id: selected_call.unwrap_or_default().into(),
                    step: node.id.clone(),
                    phase: node.phase.clone(),
                    ..Default::default()
                };
                if self.current.contains_key(&q.key(&node.id)) {
                    continue;
                }
                let mut authors = BTreeSet::new();
                if node.phase == "review"
                    && let Some(origin) = node
                        .requires
                        .iter()
                        .map(|step| q.key(step))
                        .filter(|key| self.resolved(key).is_none())
                        .filter_map(|key| self.current.get(&key))
                        .find(|id| self.attempts[*id].request.competing)
                {
                    q.inputs = self.comparison_inputs(origin)?;
                    if q.inputs.len() < 2 {
                        continue;
                    }
                    q.compare = true;
                    authors = self.batch_authors(origin);
                }
                if self.selection(c, &q, false).is_err()
                    || !flow::team(c, None, Some(node))?
                        .into_iter()
                        .any(|(p, route)| {
                            self.candidate(c, p, route, &node.phase)
                                && p.model
                                    .as_deref()
                                    .is_none_or(|m| !authors.contains(&model_key(m)))
                                && providers::client_available(&c.targets[&p.integration])
                        })
                {
                    continue;
                }
                let mut step = json!({"workflow":workflow,"step":node.id,"phase":node.phase});
                if q.compare {
                    step["compare"] = json!(true);
                }
                if let Some(id) = selected_call {
                    step["workflow_call_id"] = json!(id);
                }
                if execution.skippable {
                    optional.push(step);
                } else {
                    steps.push(step);
                }
            }
        }
        steps.extend(optional);
        Ok(steps)
    }

    pub(super) fn workflow(&mut self, c: &Catalog, v: &Value) -> Result<Value> {
        let actions = ["workflow", "workflow_call_id", "sequence"]
            .into_iter()
            .filter(|&key| v.get(key).is_some())
            .count();
        ensure!(
            actions <= 1,
            "choose a new workflow, an existing call or a sequence"
        );
        ensure!(
            v.get("workflow").is_some()
                || (v.get("request_id").is_none() && v.get("reason").is_none()),
            "request_id and reason apply only to new workflow calls"
        );
        if actions == 0 {
            return self.view(c, None);
        }
        let e = self.workflow_entry(c)?;
        ensure!(e.graph.kind == "multi", "expected a multi-workflow");
        if let Some(a) = v.get("sequence") {
            let seq: Vec<String> = serde_json::from_value(a.clone())?;
            ensure!(
                !seq.is_empty()
                    && flow::unique(&seq)
                    && self.attempts.is_empty()
                    && self.workflow_calls.is_empty(),
                "invalid or frozen sequence"
            );
            for k in &seq {
                self.check_allowed(c, &e.graph, k)?;
            }
            self.sequence = seq;
            self.previews.clear();
            return self.view(c, None);
        }

        let mut added = false;
        let id = if v.get("workflow_call_id").is_some() {
            let call = self.workflow_call(field(v, "workflow_call_id")?)?;
            self.check_allowed(c, &e.graph, &call.workflow)?;
            call.workflow_call_id.clone()
        } else {
            let workflow = field(v, "workflow")?;
            self.check_allowed(c, &e.graph, workflow)?;
            let reason = v
                .get("reason")
                .map(|_| field(v, "reason"))
                .transpose()?
                .unwrap_or_default();
            ensure!(reason.chars().count() <= 512, "workflow reason too long");
            let request_id = v
                .get("request_id")
                .map(|_| field(v, "request_id"))
                .transpose()?;
            if let Some(existing) = request_id.and_then(|id| {
                self.workflow_calls
                    .iter()
                    .find(|c| c.request_id.as_deref() == Some(id))
            }) {
                ensure!(
                    existing.workflow == workflow && existing.workflow_reason == reason,
                    "workflow request_id conflict"
                );
                existing.workflow_call_id.clone()
            } else {
                let id = uid();
                let previous = self.sequence.iter().filter(|w| *w == workflow).count()
                    + self
                        .workflow_calls
                        .iter()
                        .filter(|c| c.workflow == workflow)
                        .count();
                self.workflow_calls.push(WorkflowCall {
                    workflow_call_id: id.clone(),
                    workflow: workflow.into(),
                    workflow_pass: previous + 1,
                    workflow_reason: reason.into(),
                    request_id: request_id.map(str::to_owned),
                });
                added = true;
                id
            }
        };
        let mut out = match self.view(c, Some(&id)) {
            Ok(view) => view,
            Err(error) => {
                if added {
                    self.workflow_calls.pop();
                }
                return Err(error);
            }
        };
        out["workflow_call_id"] = json!(id);
        Ok(out)
    }

    // A fixed sequence can feed a dynamic pass later in the same invocation.
    // Record its explicit inputs from the start, even before a pass is opened.
    pub(super) fn material_dependencies(
        &self,
        c: &Catalog,
        graph: &Graph,
        q: &Request,
        deps: &mut Map<String>,
    ) -> Result<()> {
        if graph.kind != "multi" {
            return Ok(());
        }
        for input in &q.inputs {
            let origin = self.origin(&input.run_id)?;
            let prior = &self.attempts[origin].request;
            self.check_allowed(c, graph, &prior.workflow)?;
            let key = prior.key(&prior.step);
            if q.compare {
                // A comparison intentionally consumes undecided alternatives.
                // The worker, source, batch and alternative checks run in plan().
                ensure!(
                    prior.competing && self.current_batch(origin)?,
                    "superseded alternatives"
                );
                deps.insert(key, origin.into());
            } else {
                let decision = self
                    .accepted
                    .get(&key)
                    .context("input step needs acceptance")?;
                ensure!(self.origin(decision)? == origin, "superseded input");
                if prior.competing {
                    let status = Db::open()?.status(None, decision)?;
                    let winner = &status["winner"];
                    ensure!(
                        winner["run_id"] == input.run_id && winner["worker"] == input.worker,
                        "input is not the selected alternative"
                    );
                }
                deps.insert(key, decision.clone());
            }
        }
        // Starting this step invalidates its prior decision. Never consume a
        // result that would be invalidated by that same start.
        if !deps.is_empty() {
            let own = q.key(&q.step);
            let mut visit: Vec<_> = deps.iter().map(|(k, run)| (k, run.as_str())).collect();
            let mut seen = BTreeSet::new();
            while let Some((id, run)) = visit.pop() {
                ensure!(
                    *id != own,
                    "cyclic workflow inputs, open a new workflow call"
                );
                if seen.insert(run)
                    && let Some(edges) = self.attempts[run].info["dependencies"].as_object()
                {
                    for (k, parent) in edges {
                        visit.push((k, parent.as_str().context("missing dependency run")?));
                    }
                }
            }
        }
        Ok(())
    }

    // Session calls are serialized. Check both at preview and immediately
    // before dispatch, while the interprocess queue still coordinates workers
    // from other invocations. A retry may replace a failed slot of its own batch.
    pub(super) fn write_predecessors(
        &self,
        rows: &[Value],
        retry: &Option<(String, usize)>,
    ) -> Result<Value> {
        let retry_batch = retry.as_ref().map(|(id, _)| self.origin(id)).transpose()?;
        let mut previous = Vec::new();
        for (id, plan) in &self.attempts {
            if plan.request.phase != "implement" || Some(self.origin(id)?) == retry_batch {
                continue;
            }
            let overlaps = |other: &Value| {
                rows.iter()
                    .any(|row| ar_storage::interferes(&row["write_keys"], &other["write_keys"]))
            };
            if !plan.rows.iter().any(overlaps) {
                continue;
            }
            let status = Db::open()?.status(None, id)?;
            if status["decision"].is_null() && status["accepted_run"].is_null() {
                for worker in status["workers"].as_array().context("missing workers")? {
                    if overlaps(worker)
                        && worker["state"]
                            .as_str()
                            .is_some_and(|s| ar_storage::active(s) || s == "completed")
                    {
                        bail!(
                            "overlapping patch in {id}, decide it before previewing another edit"
                        );
                    }
                }
            }
            previous.push(id);
        }
        Ok(json!(previous))
    }
}

//! A bounded snapshot shared with the supervisor. Never forward provider
//! text, tool arguments, IDs, paths or private reasoning to activity readers.
use ar_core::{Value, json, now};
use std::sync::Mutex;

#[derive(Clone, Default, PartialEq, serde::Serialize)]
pub struct Progress {
    stage: &'static str,
    at: i64,
    steps: Vec<Step>,
    used: Option<u64>,
    size: Option<u64>,
}

#[derive(Clone, PartialEq, serde::Serialize)]
struct Step {
    #[serde(skip)]
    id: Option<String>,
    tool: &'static str,
    state: &'static str,
    time: i64,
}

impl Progress {
    // Chunks and token counters can refresh a live snapshot without
    // appending another identical event to the persistent journal.
    pub fn new_event(&self, last: &Self) -> Option<Value> {
        if self.stage == last.stage && self.steps.first() == last.steps.first() {
            return None;
        }
        let mut event = json!({"stage":self.stage});
        if self.stage == "tool" {
            event["steps"] = json!(self.steps.first().as_slice());
        }
        Some(event)
    }
}

#[derive(Default)]
pub struct Reporter(Mutex<Progress>);

impl Reporter {
    pub fn snapshot(&self) -> Progress {
        self.0.lock().unwrap().clone()
    }

    pub(super) fn stage(&self, stage: &'static str) {
        let mut p = self.0.lock().unwrap();
        p.stage = stage;
        p.at = now() / 1000;
    }

    pub(super) fn acp(&self, update: &Value) {
        match update["sessionUpdate"].as_str().unwrap_or_default() {
            "agent_thought_chunk" => self.stage("thinking"),
            "agent_message_chunk" => self.stage("answering"),
            "tool_call" | "tool_call_update" => {
                self.tool(
                    &update["toolCallId"],
                    &update["kind"],
                    update["status"].as_str(),
                );
            }
            "usage_update" => {
                let mut p = self.0.lock().unwrap();
                p.used = update["used"].as_u64().or(p.used);
                p.size = update["size"].as_u64().or(p.size);
            }
            _ => {}
        }
    }

    pub(super) fn cli(&self, frame: &Value) {
        let item = &frame["item"];
        let part = &frame["part"];
        match frame["type"].as_str().unwrap_or_default() {
            "item.started" | "item.updated" | "item.completed" => match item["type"].as_str() {
                Some("agent_message") => self.stage("answering"),
                Some("reasoning") => self.stage("thinking"),
                Some("command_execution" | "file_change" | "mcp_tool_call" | "web_search") => {
                    let state = if frame["type"] == "item.completed" {
                        match item["status"].as_str() {
                            Some("failed" | "error" | "declined" | "cancelled" | "canceled") => {
                                Some("failed")
                            }
                            _ => Some("completed"),
                        }
                    } else {
                        item["status"].as_str()
                    };
                    self.tool(&item["id"], &item["type"], state);
                }
                _ => {}
            },
            "text" => self.stage("answering"),
            "reasoning" => self.stage("thinking"),
            "tool_call" | "tool_use" => self.tool(
                &part["callID"],
                &part["tool"],
                part["state"]["status"].as_str(),
            ),
            _ => {}
        }
    }

    fn tool(&self, id: &Value, kind: &Value, status: Option<&str>) {
        let id = id.as_str().filter(|s| !s.is_empty() && s.len() <= 256);
        let mut p = self.0.lock().unwrap();
        let previous = id
            .and_then(|id| p.steps.iter().position(|s| s.id.as_deref() == Some(id)))
            .map(|index| p.steps.remove(index));
        let tool = match kind.as_str() {
            Some("read") => "read",
            Some("write" | "edit" | "file_change" | "apply_patch") => "edit",
            Some("search" | "web_search" | "glob" | "grep") => "search",
            Some("execute" | "command_execution" | "bash") => "execute",
            Some("mcp" | "mcp_tool_call") => "mcp",
            _ => previous.as_ref().map_or("tool", |s| s.tool),
        };
        let state = match status {
            Some("completed") => "completed",
            Some("failed" | "error" | "declined" | "cancelled" | "canceled") => "failed",
            Some("pending") => "pending",
            Some("in_progress" | "running") => "in_progress",
            _ => previous.as_ref().map_or("in_progress", |s| s.state),
        };
        let time = now() / 1000;
        p.stage = "tool";
        p.at = time;
        p.steps.insert(
            0,
            Step {
                id: id.map(str::to_owned),
                tool,
                state,
                time,
            },
        );
        p.steps.truncate(5);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ar_core::json;

    #[test]
    fn terminal_command_does_not_stay_active() {
        let r = Reporter::default();
        for (frame, state) in [
            ("item.started", "in_progress"),
            ("item.completed", "declined"),
        ] {
            r.cli(
                &json!({"type":frame,"item":{"id":"a","type":"command_execution","status":state}}),
            );
        }
        assert_eq!(json!(r.snapshot())["steps"][0]["state"], "failed");
    }

    #[test]
    fn only_fixed_activity_fields_survive() {
        let r = Reporter::default();
        for i in 0..8 {
            r.cli(&json!({"type":"tool_use","part":{"callID":i.to_string(),"tool":"private","state":{"status":"private"}}}));
        }
        r.acp(&json!({"sessionUpdate":"tool_call","kind":"edit","toolCallId":"private","title":"private"}));
        r.acp(&json!({"sessionUpdate":"tool_call_update","toolCallId":"private","status":"completed"}));
        r.acp(&json!({"sessionUpdate":"agent_thought_chunk","content":{"text":"private"}}));
        r.acp(&json!({"sessionUpdate":"usage_update","used":12,"size":128}));
        let v = json!(r.snapshot());
        assert_eq!(v["steps"].as_array().unwrap().len(), 5);
        assert_eq!(v["steps"][0]["tool"], "edit");
        assert_eq!(v["steps"][0]["state"], "completed");
        assert_eq!(v["steps"][1]["tool"], "tool");
        assert_eq!(v["stage"], "thinking");
        assert_eq!(v["used"], 12);
        assert!(!v.to_string().contains("private"));
        r.cli(&json!({"type":"item.completed","item":{"type":"command_execution","command":"private"}}));
        let v = json!(r.snapshot());
        assert_eq!(v["steps"][0]["tool"], "execute");
        assert_eq!(v["steps"][0]["state"], "completed");
        assert!(!v.to_string().contains("private"));
    }
}

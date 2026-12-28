"""One isolated turn using the managed Hermes installation's own interpreter."""
import json
import os
import sys
from pathlib import Path

# Keep Hermes diagnostics out of the engine's line-delimited event stream.
events, sys.stdout = sys.stdout, sys.stderr
sys.path.insert(0, sys.argv[1])
import hermes_bootstrap
from run_agent import AIAgent


def emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}), file=events, flush=True)


def tool(call_id, name, *_):
    names = {"read_file": "read", "search_files": "search", "write_file": "write", "patch": "edit"}
    emit("tool_call", part={"callID": call_id, "tool": names.get(name, "other")})


profile = Path(os.environ["HERMES_HOME"])
settings = json.loads((profile / "config.yaml").read_text())
model = settings["model"]
if model["provider"] == "openai-codex":
    auth = json.loads((profile / "auth.json").read_text())
    key = auth["providers"]["openai-codex"]["tokens"]["access_token"]
    mode = "codex_responses"
else:
    key = os.environ["ROUTE_KEY"]
    mode = settings["providers"]["route"]["api_mode"]

effort = settings["agent"]["reasoning_effort"]
agent = AIAgent(
    reasoning_config=None if effort == "default" else {"effort": effort},
    model=model["default"], provider=model["provider"], base_url=model["base_url"],
    api_key=key, api_mode=mode, cwd=os.getcwd(), quiet_mode=True,
    enabled_toolsets=settings["platform_toolsets"]["acp"], tool_start_callback=tool,
    skip_context_files=True, skip_memory=True, skip_background_review=True,
)
result = agent.run_conversation(sys.stdin.read())
if (result.get("completed") is not True or result.get("failed") or result.get("partial")
        or result.get("interrupted") or result.get("error")):
    sys.exit(1)
emit("text", part={"text": result["final_response"]})
emit("turn.completed", usage={
    "input_tokens": agent.session_input_tokens,
    "output_tokens": agent.session_output_tokens,
    "cached_input_tokens": agent.session_cache_read_tokens,
})

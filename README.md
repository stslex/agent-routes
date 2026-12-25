# Agent Routes

Agent Routes gives a coding chat a named team or a graph of steps. Invoke a command from a working folder. The agent already in the chat plans the work, selects participants, compares results and integrates changes. Workers run on filtered copies. The desktop edits configuration and monitors activity.

[Linux installation](docs/NIX.md) · [macOS installation](docs/MACOS.md) · [Upgrade from 0.x](docs/MIGRATION.md) · [MCP guide](docs/GUIDE.md) · [По-русски](docs/RU.md)

![Activity in the Linux client with synthetic data](docs/activity-light.png)

## First run

1. Install the package for your platform and a supported worker CLI. Run `agent-routes doctor`. For an existing installation, review `agent-routes migrate --preview` before opening the panel.
2. Open the panel. In **Integrations** configure the connection. In **Routes** create a route called `team`. Add the integration twice, give each occurrence a role and save. Leave either model or effort empty to let the lead choose it.
3. In **Settings** connect your MCP client and restart it. For another client, configure an absolute path to the executable and the argument `mcp`. Use the working folder as the server's launch directory or provide a single MCP file root.
4. Type `$team Investigate the intermittent build failure` in your chat. A client without command discovery can invoke `routes_open` with `command_id` set to `team`.
5. In **Activity** filter by the calling client or state. Select an invocation to see its steps, workers, effective models, funding sources and recent events. Stop an individual worker or inspect its result.

## Local development

The Rust workspace builds the CLI, MCP server, worker supervisor and private desktop protocol. The Qt 6 client uses C++20 and QML. The SwiftUI client uses [RyokuDesign from Sprint](https://github.com/stslex/ryoku-sprint/tree/8989edcaf2c7ec9c3a73a06f6e5ad92217645d47), pinned in [design/RyokuDesign](design/RyokuDesign) with its MIT license. Both clients use the same local engine and store.

~~~sh
cargo build --locked
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
AR_ISOLATION_TEST=1 python3 -B tests/contracts/test_engine.py
~~~

Python is used by the black-box test driver. The [0.x snapshot](tests/legacy) is retained for migration comparisons. Neither desktop package includes that tree. See the [implementation and verification notes](docs/ENGINE.md).

//! The client owns the lifetime of stdio. Keep that transport stable and
//! replace the server behind it at a quiescent message boundary. The first
//! server is in-process; subsequent versions replace each other, not a chain.
use super::*;
use ar_core::Installation;
use serde::Deserialize;
use std::{
    io,
    os::{
        fd::{AsFd, OwnedFd},
        unix::net::UnixStream as Socket,
    },
    process::Stdio,
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    net::UnixStream,
    process::{Child, Command},
    time::{interval, timeout},
};

const PROTOCOL: &[u8] = b"agent-routes/stdio-handoff/1\n";

// Only these anonymous sockets carry session state. Neither the host's
// JSON-RPC channel nor the catalog is a source of restart instructions.
async fn engine(
    data: UnixStream,
    mut control: UnixStream,
    session: Session,
    generation: String,
    replacement: bool,
) -> Result<()> {
    let session = Arc::new(Mutex::new(session));
    let service = Server {
        session: session.clone(),
        cwd: std::env::current_dir()?.canonicalize()?,
        generation: generation.clone(),
    }
    .serve(data)
    .await?;
    if replacement {
        // Only a compatible, initialized replacement may start the catalog
        // transaction. The parent holds the idle guard through the ACK.
        ensure!(
            control.read_u8().await? == 2,
            "missing handoff confirmation"
        );
        ar_catalog::sync_after_update(&generation)?;
        control.write_u8(1).await?;
    }
    let mut done = std::pin::pin!(service.waiting());
    loop {
        tokio::select! {
            result = &mut done => { result?; return Ok(()) }
            request = control.read_u8() => {
                if !matches!(request, Ok(1)) { return Ok(()) }
                let bytes = serde_json::to_vec(&*session.lock().await)?;
                control.write_u64(bytes.len() as u64).await?;
                control.write_all(&bytes).await?;
            }
        }
    }
}

fn socket(fd: OwnedFd) -> Result<UnixStream> {
    let stream = Socket::from(fd);
    ensure!(
        stream.peer_addr()?.is_unnamed(),
        "expected anonymous local socket"
    );
    stream.set_nonblocking(true)?;
    Ok(UnixStream::from_std(stream)?)
}

// A replacement receives two private socket pairs, never the client's fds.
// The first write identifies the protocol and the actual installed image
// before the parent shares any state with a candidate.
pub async fn handoff() -> Result<()> {
    let mut control = socket(io::stdin().as_fd().try_clone_to_owned()?)?;
    let data = socket(io::stdout().as_fd().try_clone_to_owned()?)?;
    let generation = Installation::current()?.generation;
    control.write_all(PROTOCOL).await?;
    control.write_all(generation.as_bytes()).await?;
    let state = read_session(&mut control).await?;
    engine(
        data,
        control,
        serde_json::from_slice(&state)?,
        generation,
        true,
    )
    .await
}

async fn read_session(control: &mut UnixStream) -> Result<Vec<u8>> {
    let size = usize::try_from(control.read_u64().await?)?;
    let mut state = Vec::new();
    state.try_reserve_exact(size)?;
    state.resize(size, 0);
    control.read_exact(&mut state).await?;
    Ok(state)
}

struct Backend {
    data: BufReader<UnixStream>,
    control: UnixStream,
    child: Option<Child>,
}

impl Backend {
    async fn replace(
        &mut self,
        install: &Installation,
        next: &str,
        handshake: &Handshake,
    ) -> Result<Self> {
        let (data, input) = Socket::pair()?;
        let (control, private) = Socket::pair()?;
        let mut cmd = Command::new(&install.launcher);
        let child = cmd
            .arg("_mcp-handoff")
            .stdin(Stdio::from(OwnedFd::from(private)))
            .stdout(Stdio::from(OwnedFd::from(input)))
            .kill_on_drop(true)
            .spawn()?;
        drop(cmd);
        let mut candidate = Self {
            data: BufReader::new(socket(data.into())?),
            control: socket(control.into())?,
            child: Some(child),
        };
        let hello = [PROTOCOL, next.as_bytes()].concat();
        let mut actual = vec![0; hello.len()];
        timeout(
            Duration::from_secs(3),
            candidate.control.read_exact(&mut actual),
        )
        .await??;
        ensure!(hello == actual, "incompatible replacement engine");

        // No client RPC or running job is outstanding. Keep the old server
        // intact until session decoding, MCP initialization and sync succeed.
        self.control.write_u8(1).await?;
        let state = read_session(&mut self.control).await?;
        timeout(Duration::from_secs(15), async {
            candidate.control.write_u64(state.len() as u64).await?;
            candidate.control.write_all(&state).await?;
            let transport = &mut candidate.data;
            transport.get_mut().write_all(&handshake.init).await?;
            let mut answer = Vec::new();
            transport.read_until(b'\n', &mut answer).await?;
            let reply: Value = serde_json::from_slice(&answer)?;
            ensure!(
                reply["result"]["protocolVersion"].as_str() == Some(&handshake.version),
                "incompatible MCP version"
            );
            if handshake.initialized {
                transport
                    .get_mut()
                    .write_all(b"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n")
                    .await?;
            }
            Ok::<_, anyhow::Error>(())
        })
        .await??;
        // Never time out (and kill) a candidate in the middle of a journalled write.
        ensure!(
            Installation::identity(&install.launcher)? == next,
            "installation changed"
        );
        candidate.control.write_u8(2).await?;
        ensure!(
            candidate.control.read_u8().await? == 1,
            "replacement sync failed"
        );
        Ok(candidate)
    }

    async fn stop(self) {
        drop(self.data);
        drop(self.control);
        if let Some(mut child) = self.child {
            // A committed replacement is retired only when idle or the
            // client's transport has closed.
            let _ = timeout(Duration::from_secs(1), child.wait()).await;
        }
    }
}

#[derive(Deserialize)]
struct Header {
    method: Option<String>,
    id: Option<Value>,
}

#[derive(Default)]
struct Handshake {
    init: Vec<u8>,
    version: String,
    initialized: bool,
}

pub async fn serve(host: Option<String>, model: Option<String>) -> Result<()> {
    let mut install = Installation::current()?;
    ar_runtime::sync_on_launch();
    if let Err(error) = ar_catalog::refresh_mcp_commands() {
        eprintln!("Could not refresh Agent Routes commands: {error}");
    }
    let (data, server) = UnixStream::pair()?;
    let (control, private) = UnixStream::pair()?;
    let session = Session::new(host.unwrap_or_else(|| "MCP".into()), model);
    tokio::spawn(engine(
        server,
        private,
        session,
        install.generation.clone(),
        false,
    ));
    let mut backend = Backend {
        data: BufReader::new(data),
        control,
        child: None,
    };
    let mut input = BufReader::new(tokio::io::stdin());
    let mut output = tokio::io::stdout();
    let (mut client, mut reply) = (Vec::new(), Vec::new());
    let mut handshake = Handshake::default();
    let mut pending = 0usize;
    let mut failed: Option<(String, Instant)> = None;
    let mut timer = interval(Duration::from_secs(1));
    timer.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    loop {
        tokio::select! {
            n = input.read_until(b'\n', &mut client) => {
                if n? == 0 { break }
                if let Ok(header) = serde_json::from_slice::<Header>(&client) {
                    if header.id.is_some() && header.method.is_some() {
                        pending += 1;
                    }
                    match header.method.as_deref() {
                        Some("initialize") if handshake.init.is_empty() => handshake.init.clone_from(&client),
                        Some("notifications/initialized") => handshake.initialized = true,
                        _ => {}
                    }
                }
                backend.data.get_mut().write_all(&client).await?;
                client.clear();
            }
            n = backend.data.read_until(b'\n', &mut reply) => {
                ensure!(n? != 0, "MCP engine disconnected");
                if let Ok(Header { method: None, id: Some(_) }) = serde_json::from_slice(&reply) {
                    pending = pending.saturating_sub(1);
                    if handshake.version.is_empty() && !handshake.init.is_empty()
                        && let Ok(response) = serde_json::from_slice::<Value>(&reply)
                        && let Some(v) = response["result"]["protocolVersion"].as_str() {
                        handshake.version = v.to_owned();
                    }
                }
                output.write_all(&reply).await?;
                output.flush().await?;
                reply.clear();
            }
            _ = timer.tick() => {
                if pending != 0 || !reply.is_empty() || handshake.version.is_empty() { continue; }
                let Ok(next) = Installation::identity(&install.launcher) else { continue };
                if next == install.generation { continue }
                if failed.as_ref().is_some_and(|(key, at)| key == &next && at.elapsed() < Duration::from_secs(5)) {
                    continue;
                }
                let Ok(Some(_idle)) = ar_storage::idle_guard() else { continue };
                match backend.replace(&install, &next, &handshake).await {
                    Ok(candidate) => {
                        install.generation = next;
                        failed = None;
                        std::mem::replace(&mut backend, candidate).stop().await;
                    }
                    Err(e) => {
                        eprintln!("MCP replacement deferred: {e}");
                        failed = Some((next, Instant::now()));
                    }
                }
            }
        }
    }
    backend.stop().await;
    Ok(())
}

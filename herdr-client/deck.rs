//! Linux-only local control for the deck-enabled Herdr 0.9.5 TUI.
//! No keyboard, terminal surface contents, or general-purpose API forwarding.
use super::{ClientEndpointFocusTarget, ClientEndpointId, ClientEndpointStatus, ClientShellMode, ClientShellState};
use crate::client::{endpoint::{ProfileId, SavedSshEndpoint}, events::ClientLoopEvent};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{fs, io::{self, Read, Write}, mem, os::{fd::AsRawFd, unix::{fs::{MetadataExt, OpenOptionsExt, PermissionsExt}, net::{UnixListener, UnixStream}}}, path::PathBuf, sync::mpsc, time::{Duration, Instant}};
use tokio::sync::mpsc::Sender;

const MAX_REQUEST: u64 = 512;
const MAX_RESULT: usize = 4 * 1024 * 1024;
const TIMEOUT: Duration = Duration::from_secs(7);

type Reply = Result<Value, String>;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Command { Inventory, Focus { machine: String, pane: String } }

pub(crate) struct Request {
    command: Command,
    reply: mpsc::Sender<Reply>,
    expires: Instant,
}

pub(crate) struct Pending {
    endpoint: ClientEndpointId,
    pane: String,
    boot: String,
    expires: Instant,
    reply: mpsc::Sender<Reply>,
}

fn owner(stream: &UnixStream) -> io::Result<libc::uid_t> {
    let mut credentials = mem::MaybeUninit::<libc::ucred>::uninit();
    let mut size = mem::size_of::<libc::ucred>() as libc::socklen_t;
    // Linux initializes a complete ucred on a successful SO_PEERCRED call.
    let rc = unsafe { libc::getsockopt(stream.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED, credentials.as_mut_ptr().cast(), &mut size) };
    if rc != 0 { return Err(io::Error::last_os_error()); }
    if size as usize != mem::size_of::<libc::ucred>() { return Err(io::Error::other("short peer credential")); }
    Ok(unsafe { credentials.assume_init() }.uid)
}

pub(crate) fn listen(tx: Sender<ClientLoopEvent>) -> io::Result<()> {
    let dir = PathBuf::from(std::env::var_os("XDG_RUNTIME_DIR").ok_or_else(|| io::Error::other("XDG_RUNTIME_DIR is not set"))?);
    let uid = unsafe { libc::geteuid() };
    let metadata = fs::symlink_metadata(&dir)?;
    if !dir.is_absolute() || !metadata.is_dir() || metadata.uid() != uid || metadata.mode() & 0o077 != 0 {
        return Err(io::Error::other("XDG_RUNTIME_DIR must be a private directory owned by this user"));
    }
    // Hold the advisory lock through the listener's entire lifetime. Only the lock
    // owner can clean a socket left by a dead client. Never replace a live client.
    let lock = fs::OpenOptions::new().create(true).truncate(false).write(true).mode(0o600).open(dir.join("herdr-deck.lock"))?;
    lock.try_lock().map_err(|_| io::Error::other("another herdr-deck-client is already attached"))?;
    let path = dir.join("herdr-deck.sock");
    match fs::remove_file(&path) {
        Ok(()) => {}, Err(e) if e.kind() == io::ErrorKind::NotFound => {}, Err(e) => return Err(e),
    }
    let listener = UnixListener::bind(&path)?;
    fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
    std::thread::Builder::new().name("deck control".into()).spawn(move || {
        let _lock = lock;
        for stream in listener.incoming() {
            let Ok(mut stream) = stream else { break; };
            if owner(&stream).ok() != Some(uid) { continue; }
            let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
            let _ = stream.set_write_timeout(Some(Duration::from_secs(1)));
            let reply = serve(&stream, &tx);
            let envelope = match reply { Ok(value) => json!({"result":value}), Err(error) => json!({"error":error}) };
            if let Ok(bytes) = serde_json::to_vec(&envelope) {
                let bytes = if bytes.len() <= MAX_RESULT { &bytes[..] } else { br#"{"error":"Herdr inventory exceeds the response limit"}"# };
                let _ = stream.write_all(bytes);
            }
        }
        let _ = fs::remove_file(path);
    })?;
    Ok(())
}

fn serve(stream: &UnixStream, tx: &Sender<ClientLoopEvent>) -> Reply {
    let mut bytes = Vec::new();
    stream.take(MAX_REQUEST + 1).read_to_end(&mut bytes).map_err(|_| "Incomplete deck request")?;
    if bytes.len() as u64 > MAX_REQUEST { return Err("Deck request too large".into()); }
    let command = serde_json::from_slice(&bytes).map_err(|_| "Invalid deck request")?;
    let (reply, rx) = mpsc::channel();
    tx.try_send(ClientLoopEvent::Deck(Request { command, reply, expires: Instant::now() + TIMEOUT }))
        .map_err(|_| "Herdr is busy; try the deck key again")?;
    rx.recv_timeout(TIMEOUT).map_err(|_| "No visible selection confirmed; check the machine connection in Herdr")?
}

pub(crate) fn handle(request: Request, shell: &ClientShellState, profiles: &[SavedSshEndpoint], pending: &mut Option<Pending>) -> Option<ClientLoopEvent> {
    let Request { command, reply, expires } = request;
    if Instant::now() >= expires { return None; }
    let result = match command {
        Command::Inventory => Ok(inventory(shell, profiles)),
        Command::Focus { machine, pane } => match (|| {
            if shell.mode != ClientShellMode::Terminal || shell.overlay.is_some() || shell.popup_terminal_id.is_some() {
                return Err("Close the Herdr dialog or leave navigation/copy mode before selecting an agent".into());
            }
            let endpoint = if machine.is_empty() { ClientEndpointId::Local } else { ClientEndpointId::Ssh(ProfileId::parse(machine)?) };
            let current = shell.endpoints.iter().find(|e| e.endpoint_id == endpoint)
                .ok_or("Machine is no longer saved in this Herdr client")?;
            let snapshot = current.snapshot.as_deref().filter(|_| shell.endpoint_is_online(&endpoint))
                .ok_or("Machine is offline in this Herdr client; check its sidebar connection")?;
            if !pane.is_empty() && !snapshot.agents.iter().any(|a| a.pane_id == pane) {
                return Err("This agent left the selected machine; refresh the deck".into());
            }
            let target = (!pane.is_empty()).then(|| ClientEndpointFocusTarget::Pane(pane.clone()));
            *pending = Some(Pending { endpoint: endpoint.clone(), pane, boot: snapshot.boot_id.clone(), expires, reply: reply.clone() });
            Ok(ClientLoopEvent::ActivateEndpoint { endpoint_id: endpoint, target, force: false })
        })() {
            Ok(event) => return Some(event),
            Err(error) => Err(error),
        },
    };
    let _ = reply.send(result);
    None
}

pub(crate) fn observe(pending: &mut Option<Pending>, shell: Option<&ClientShellState>, presentation_ready: bool) {
    let (Some(p), Some(shell)) = (pending.as_ref(), shell) else { return; };
    let result = if Instant::now() >= p.expires {
        Err("Herdr timed out waiting for the selected surface".into())
    } else if !shell.endpoint_is_online(&p.endpoint) {
        Err("Machine disconnected before Herdr could display the target".into())
    } else if presentation_ready && shell.endpoint_is_active(&p.endpoint) && shell.overlay.is_none() && shell.popup_terminal_id.is_none()
        && shell.pane_surface.as_ref().is_some_and(|s| s.boot_id == p.boot && (p.pane.is_empty() || s.panes.iter().any(|v| v.focused && v.pane_id == p.pane))) {
        Ok(Value::Bool(true))
    } else { return; };
    let _ = pending.take().unwrap().reply.send(result);
}

fn inventory(shell: &ClientShellState, profiles: &[SavedSshEndpoint]) -> Value {
    Value::Array(shell.endpoints.iter().filter(|e| e.status != ClientEndpointStatus::Disabled).map(|e| {
        let (id, session) = match &e.endpoint_id {
            ClientEndpointId::Local => ("", crate::session::active_name().unwrap_or_else(|| "default".into())),
            ClientEndpointId::Ssh(id) => (id.as_str(), profiles.iter().find(|p| p.id == *id).map(|p| p.session.clone()).unwrap_or_default()),
        };
        let online = shell.endpoint_is_online(&e.endpoint_id);
        let s = e.snapshot.as_deref().filter(|_| online);
        json!({"id":id,"label":e.label,"session":session,"selected":shell.endpoint_is_active(&e.endpoint_id),"online":online,
            "workspaces":s.into_iter().flat_map(|s| &s.workspaces).map(|w| json!({"workspace_id":w.workspace_id,"number":w.number,"label":w.label,"branch":w.branch})).collect::<Vec<_>>(),
            "tabs":s.into_iter().flat_map(|s| &s.tabs).map(|t| json!({"tab_id":t.tab_id,"workspace_id":t.workspace_id,"number":t.number,"label":t.label})).collect::<Vec<_>>(),
            "panes":s.into_iter().flat_map(|s| &s.panes).map(|p| json!({"pane_id":p.pane_id,"cwd":p.cwd,"foreground_cwd":p.foreground_cwd})).collect::<Vec<_>>(),
            "agents":s.into_iter().flat_map(|s| &s.agents).map(|a| json!({"pane_id":a.pane_id,"workspace_id":a.workspace_id,"tab_id":a.tab_id,"agent":a.agent,"display_agent":a.display_agent,"name":a.name,"agent_status":a.agent_status})).collect::<Vec<_>>()})
    }).collect())
}

// delegation-core dashboard — Tauri backend.
//
// Finds the JSON API the frontend talks to. Since v0.11 the delegation-core
// daemon serves that API itself (see daemon_dashboard_port below), because it
// already holds the VaultManager the API needs.
//
// Since 15/12/2026 the app is the instance when no daemon answers: it starts
// the whole daemon (`python -m delegation_core run`: MCP, schedule, services
// and this API in one process) as its child, and stops it when the window
// closes. The daemon is told who started it (DELEGATION_CORE_DONO=app) and to
// exit if this process dies without closing the window
// (DELEGATION_CORE_PAI_PID, watched in instancia.py). A daemon that was
// already running (a service, a terminal) is only used, never stopped.
//
// When the daemon cannot come up (its panel port is off or taken by something
// else, it exits, or it does not answer in time), the app falls back to the
// older, smaller process below, which serves only this API.
//
// That fallback spawns delegation-core's own dashboard_api.py (a small stdlib
// http.server JSON API, see src/delegation_core/dashboard_api.py) as a child
// process, using plain std::process::Command from Rust setup code rather than
// tauri-plugin-shell — this doesn't need the frontend/webview to be allowed to
// execute shell commands, since it's the Rust backend spawning a fixed,
// hardcoded program, not the JS side invoking one. Keeps the capabilities
// file (src-tauri/capabilities/default.json) at its default permissions.
//
// dashboard_api.py prints "dashboard_api listening on http://127.0.0.1:<port>"
// as its first stdout line (it's told to bind port 0, i.e. "pick a free one",
// so the actual port isn't known ahead of time) — that line is parsed to learn
// which port to hand the frontend via the get_api_port command.

use std::io::{BufRead, BufReader};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::Duration;

use tauri::{Manager, State};
use tauri_plugin_dialog::{DialogExt, MessageDialogKind};

struct SidecarState {
    port: u16,
    /// Who owns the process behind `port`: "external" (a daemon this app found
    /// running), "app" (the daemon this app started) or "app-panel-only" (the
    /// API-only fallback this app started). The Instance screen shows it.
    owner: &'static str,
    /// Bearer token the API demands. Read from config.json, never baked in: the
    /// daemon or the sidecar generates it on first start.
    token: String,
    child: Mutex<Option<Child>>,
}

/// `server_token` from ~/.delegation_core/config.json, or empty when there is
/// none yet. Empty is not an error here: the sidecar generates the token when
/// it starts, so the caller re-reads after spawning it.
fn read_server_token() -> String {
    let Ok(home) = std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")) else {
        return String::new();
    };
    let mut cfg_path = PathBuf::from(home);
    cfg_path.push(".delegation_core");
    cfg_path.push("config.json");
    std::fs::read_to_string(&cfg_path)
        .ok()
        .and_then(|raw| serde_json::from_str::<serde_json::Value>(sem_bom(&raw)).ok())
        .and_then(|cfg| cfg.get("server_token").and_then(|v| v.as_str()).map(str::to_owned))
        .unwrap_or_default()
}

/// O texto sem a marca de ordem de bytes que o Bloco de Notas poe no comeco: o serde_json a recusa.
fn sem_bom(texto: &str) -> &str {
    texto.strip_prefix('\u{feff}').unwrap_or(texto)
}

fn venv_python() -> Result<PathBuf, SidecarError> {
    if let Ok(py) = std::env::var("DELEGATION_CORE_PYTHON") {
        let p = PathBuf::from(py);
        if p.exists() {
            return Ok(p);
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| SidecarError::NoHomeDir)?;
    let mut path = PathBuf::from(home);
    path.push(".delegation_core");
    path.push("venv");
    if cfg!(windows) {
        path.push("Scripts");
        path.push("python.exe");
    } else {
        path.push("bin");
        path.push("python3");
    }
    Ok(path)
}

/// Port the daemon serves the dashboard API on, when it is serving it.
///
/// Since v0.11 delegation-core runs as one HTTP daemon that already holds a
/// warm VaultManager, and it serves these same routes itself on
/// `dashboard_port`. Spawning the sidecar anyway would put a second copy of
/// BGE-m3 on the GPU (2314 MiB, measured) to answer the same questions, so the
/// daemon is tried first and the sidecar is the fallback for a machine running
/// no daemon.
///
/// The probe is a real GET of /api/status rather than a bare TCP connect: the
/// point is to identify the service, and something else holding the port would
/// pass a connect check and then fail every request the dashboard makes.
fn daemon_dashboard_port() -> Option<u16> {
    if let Ok(env_port) = std::env::var("DELEGATION_CORE_DASHBOARD_PORT") {
        if let Ok(p) = env_port.parse::<u16>() {
            if p > 0 {
                return Some(p);
            }
        }
    }

    let port = config_dashboard_port()?;

    // The API rejects every request without the bearer token, so a daemon we
    // hold no token for cannot be used: fall back to the sidecar, which mints
    // one, instead of treating a 401 as "answering" and showing empty panels.
    let token = read_server_token();
    if token.is_empty() {
        return None;
    }

    if daemon_answers(port, &token) {
        Some(port)
    } else {
        None
    }
}

/// `dashboard_port` from config.json: None when the file is missing or the
/// panel is off (0).
fn config_dashboard_port() -> Option<u16> {
    config_dashboard_port_at(&config_json_path()?).ok()
}

fn config_json_path() -> Option<PathBuf> {
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .ok()?;
    let mut cfg_path = PathBuf::from(home);
    cfg_path.push(".delegation_core");
    cfg_path.push("config.json");
    Some(cfg_path)
}

/// The same reading, from a given file, saying why there is no port: NoConfig
/// when the file is missing (it used to come out as PanelOff, whose message
/// blames dashboard_port), PanelOff when the port is 0 or the file is unreadable.
fn config_dashboard_port_at(cfg_path: &std::path::Path) -> Result<u16, SidecarError> {
    if !cfg_path.exists() {
        return Err(SidecarError::NoConfig);
    }
    let raw = std::fs::read_to_string(cfg_path).map_err(|_| SidecarError::PanelOff)?;
    let cfg: serde_json::Value = serde_json::from_str(sem_bom(&raw)).map_err(|_| SidecarError::PanelOff)?;
    // Absent means a config written before this existed, which the Python side
    // reads as its own default rather than as "off". 0 is the explicit "off".
    let port = cfg
        .get("dashboard_port")
        .and_then(|v| v.as_u64())
        .unwrap_or(8788);
    if port == 0 || port > u16::MAX as u64 {
        return Err(SidecarError::PanelOff);
    }
    Ok(port as u16)
}

/// Something accepts connections on the port (it did not answer as the
/// daemon, or daemon_dashboard_port would have found it).
fn port_in_use(port: u16) -> bool {
    use std::net::{SocketAddr, TcpStream};
    TcpStream::connect_timeout(
        &SocketAddr::from(([127, 0, 0, 1], port)),
        Duration::from_millis(300),
    )
    .is_ok()
}

fn daemon_answers(port: u16, token: &str) -> bool {
    use std::io::Write;
    use std::net::{SocketAddr, TcpStream};

    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, DAEMON_PROBE_TIMEOUT) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(DAEMON_PROBE_TIMEOUT));
    let _ = stream.set_write_timeout(Some(DAEMON_PROBE_TIMEOUT));

    let req = format!(
        "GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\
         Authorization: Bearer {token}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(req.as_bytes()).is_err() {
        return false;
    }
    read_status_line(&mut stream).is_some_and(|line| status_line_is_200(&line))
}

/// Longest status line worth waiting for. A real one is ~15 bytes
/// ("HTTP/1.0 200 OK"); anything that long without a newline is not HTTP.
const MAX_STATUS_LINE: usize = 256;

/// Reads until the status line is complete, however TCP chose to split it.
///
/// This used to be one `read()` into a 64-byte buffer. A read returns whatever
/// has arrived, not what was asked for, so a legitimate short read ("HTTP/1.")
/// failed the `starts_with("HTTP/1.x 200")` check, the daemon was judged absent,
/// and the dashboard spawned its own sidecar: a second copy of BGE-m3, 2314 MiB
/// of VRAM, to answer questions the daemon was already answering.
fn read_status_line(stream: &mut impl std::io::Read) -> Option<String> {
    let mut buf: Vec<u8> = Vec::with_capacity(64);
    let mut chunk = [0u8; 64];
    while buf.len() < MAX_STATUS_LINE && !buf.contains(&b'\n') {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return None,
        }
    }
    let end = buf.iter().position(|&b| b == b'\n')?;
    Some(String::from_utf8_lossy(&buf[..end]).trim_end().to_owned())
}

fn status_line_is_200(line: &str) -> bool {
    line.starts_with("HTTP/1.0 200") || line.starts_with("HTTP/1.1 200")
}

/// Short on purpose: this runs before any window exists, against a loopback
/// port that is either answering or not. A daemon too busy to answer in this
/// window is treated as absent, which costs a sidecar, not a failure.
const DAEMON_PROBE_TIMEOUT: Duration = Duration::from_secs(2);

/// Everything that can go wrong starting the sidecar, as data rather than a
/// panic — a packaged app launched by double-clicking an icon has no attached
/// terminal, so a panic is just a silent crash with nothing to show the user.
enum SidecarError {
    NoHomeDir,
    VenvMissing(PathBuf),
    SpawnFailed(std::io::Error),
    NoStdout,
    ReadFailed(std::io::Error),
    PortUnparseable(String),
    StartupTimeout,
    /// The daemon this app started exited before its panel answered.
    DaemonExited(Option<i32>),
    /// dashboard_port is 0: the daemon would serve no panel, so starting it
    /// would not give this window an API.
    PanelOff,
    /// No config.json yet: the first open on this computer. The panel-only
    /// process serves the first-open screen (primeira_abertura.py).
    NoConfig,
    /// DELEGATION_CORE_APP_PANEL_ONLY asked for the panel-only process.
    PanelOnlyRequested,
    /// Something that is not the daemon holds the panel port.
    PortTaken(u16),
}

impl SidecarError {
    /// Text for the dialog a double-click launch can actually see. Kept generic
    /// for the NoStdout/ReadFailed/PortUnparseable cases (a user with no
    /// terminal attached can't act on a raw io::Error anyway) — the specifics
    /// still go to stderr via log_details(), which matters when there IS a
    /// terminal (npm run tauri dev).
    fn user_message(&self) -> String {
        match self {
            SidecarError::NoHomeDir => "delegation-core could not determine your home \
                 directory (neither HOME nor USERPROFILE is set), so it doesn't know \
                 where to find its Python environment.\n\n\
                 Try relaunching this app from a normal desktop session or terminal."
                .to_string(),
            SidecarError::VenvMissing(path) => format!(
                "delegation-core isn't set up yet.\n\n\
                 Expected a Python environment at:\n{}\n\n\
                 Run the delegation-core installer (install.sh / install.bat / \
                 install.command), or `delegation-core setup` in a terminal, \
                 then relaunch this app.",
                path.display()
            ),
            SidecarError::SpawnFailed(e) => format!(
                "Could not start delegation-core's local API process.\n\n{e}\n\n\
                 Try running `delegation-core setup` in a terminal to check for \
                 a broken install, then relaunch this app."
            ),
            SidecarError::NoStdout | SidecarError::ReadFailed(_) | SidecarError::PortUnparseable(_) => {
                "delegation-core's local API process started but didn't report \
                 its port correctly. This usually means the install is corrupted.\n\n\
                 Try re-running the installer, then relaunch this app."
                    .to_string()
            }
            SidecarError::StartupTimeout => format!(
                "delegation-core's local API process didn't finish starting up \
                 within {} seconds — it normally takes a few seconds.\n\n\
                 Try relaunching this app; if it keeps happening, re-run the \
                 delegation-core installer.",
                SIDECAR_STARTUP_TIMEOUT.as_secs()
            ),
            SidecarError::DaemonExited(code) => format!(
                "The delegation-core daemon stopped while starting (exit code {}). \
                 Its log is in ~/.delegation_core.",
                code.map_or_else(|| "none".to_string(), |c| c.to_string())
            ),
            SidecarError::PanelOff => "dashboard_port is 0 in config.json, so the daemon \
                 would serve no panel."
                .to_string(),
            SidecarError::NoConfig => "There is no config.json yet (first open on this \
                 computer): the panel opens on the first-open screen."
                .to_string(),
            SidecarError::PanelOnlyRequested => "DELEGATION_CORE_APP_PANEL_ONLY is set, so \
                 this app starts only the panel process."
                .to_string(),
            SidecarError::PortTaken(port) => format!(
                "Port {port} (dashboard_port) is held by a program that is not \
                 the delegation-core daemon."
            ),
        }
    }

    /// The specifics user_message() deliberately omits, for whoever does have
    /// a terminal attached (`npm run tauri dev`, or stderr redirected to a log).
    fn log_details(&self) {
        match self {
            SidecarError::NoStdout => eprintln!("sidecar error: child process has no stdout"),
            SidecarError::ReadFailed(e) => eprintln!("sidecar error: failed to read first stdout line: {e}"),
            SidecarError::PortUnparseable(line) => {
                eprintln!("sidecar error: could not parse port from sidecar output: {line:?}")
            }
            SidecarError::StartupTimeout => eprintln!(
                "sidecar error: no port line on stdout within {}s (BGE/ChromaDB init wedged?)",
                SIDECAR_STARTUP_TIMEOUT.as_secs()
            ),
            SidecarError::NoHomeDir
            | SidecarError::VenvMissing(_)
            | SidecarError::SpawnFailed(_)
            | SidecarError::DaemonExited(_)
            | SidecarError::PanelOff
            | SidecarError::NoConfig
            | SidecarError::PanelOnlyRequested
            | SidecarError::PortTaken(_) => {} // already in user_message()
        }
    }
}

/// Generous vs. the observed ~2-4s BGE/ChromaDB init, so it only ever fires on
/// a genuinely wedged sidecar, never as a false positive on a slow disk.
const SIDECAR_STARTUP_TIMEOUT: Duration = Duration::from_secs(120);

/// Win32 process-creation flag: run a console program with no console window.
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn spawn_dashboard_api() -> Result<(u16, Child), SidecarError> {
    let python = venv_python()?;
    if !python.exists() {
        return Err(SidecarError::VenvMissing(python));
    }

    // --parent-pid arms a watchdog in dashboard_api.py that exits when this
    // process dies — the on_window_event(Destroyed) kill below never fires on
    // a hard kill (SIGKILL/crash), and each orphaned sidecar holds ~600MB of
    // GPU memory. Chosen over Linux-only prctl(PR_SET_PDEATHSIG) because it's
    // one portable mechanism for all three shipped platforms and needs no new
    // crate dependency (prctl would require libc + unsafe pre_exec).
    let mut command = Command::new(&python);
    command
        .args(["-m", "delegation_core.dashboard_api", "--port", "0", "--parent-pid"])
        .arg(std::process::id().to_string())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    // Windows: this app is a GUI process (windows_subsystem = "windows") with no
    // console, so a console-subsystem child like python.exe is handed a NEW, visible
    // console, even with its stdout piped, and it stays open for as long as the
    // sidecar lives. CREATE_NO_WINDOW gives it a hidden console instead.
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command.spawn().map_err(SidecarError::SpawnFailed)?;

    match read_sidecar_port(&mut child) {
        Ok(port) => Ok((port, child)),
        Err(e) => {
            // Every post-spawn failure exits via the error dialog — reap the
            // child here or it outlives the app as an orphan holding the GPU.
            let _ = child.kill();
            let _ = child.wait();
            Err(e)
        }
    }
}

/// Bounds a daemon start that never answers. A test daemon started by
/// spawn_daemon() on this project's PC answered in about 4 s (15/12/2026:
/// throwaway HOME from the test-drive, empty vault); a real
/// vault on a cold disk takes longer, and this only stops a wedged start from
/// leaving the app with no window forever.
const DAEMON_STARTUP_TIMEOUT: Duration = Duration::from_secs(180);

/// DELEGATION_CORE_APP_PANEL_ONLY counts when set to something other than
/// empty, 0, false, no or off: before 15/12/2026 any value counted, 0 included.
fn panel_only_requested(value: Option<&std::ffi::OsStr>) -> bool {
    match value.and_then(|v| v.to_str()) {
        None => value.is_some(),
        Some(v) => !matches!(v.trim().to_ascii_lowercase().as_str(), "" | "0" | "false" | "no" | "off"),
    }
}

/// Starts the whole daemon as this app's child and waits for its panel API.
fn spawn_daemon() -> Result<(u16, Child), SidecarError> {
    let python = venv_python()?;
    if !python.exists() {
        return Err(SidecarError::VenvMissing(python));
    }
    let port = config_dashboard_port_at(&config_json_path().ok_or(SidecarError::NoHomeDir)?)?;
    if port_in_use(port) {
        return Err(SidecarError::PortTaken(port));
    }
    let mut command = Command::new(&python);
    command
        .args(["-m", "delegation_core", "run"])
        .env("DELEGATION_CORE_DONO", "app")
        .env("DELEGATION_CORE_PAI_PID", std::process::id().to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::inherit());
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command.spawn().map_err(SidecarError::SpawnFailed)?;
    match wait_for_daemon(&mut child, port, DAEMON_STARTUP_TIMEOUT, read_server_token) {
        Ok(()) => Ok((port, child)),
        Err(e) => {
            stop_child(&mut child);
            Err(e)
        }
    }
}

/// Polls until the daemon's panel answers with the token from config.json
/// (the daemon writes it on its first start, so it is read on every round).
/// A child that exits ends the wait at once instead of at the timeout.
fn wait_for_daemon(
    child: &mut Child,
    port: u16,
    timeout: Duration,
    read_token: impl Fn() -> String,
) -> Result<(), SidecarError> {
    let start = std::time::Instant::now();
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(SidecarError::DaemonExited(status.code()));
        }
        let token = read_token();
        if !token.is_empty() && daemon_answers(port, &token) {
            return Ok(());
        }
        if start.elapsed() >= timeout {
            return Err(SidecarError::StartupTimeout);
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}

/// How long a stopping daemon gets to close its ports and files before SIGKILL.
#[cfg(unix)]
const STOP_GRACE: Duration = Duration::from_secs(10);

#[cfg(all(test, unix))]
thread_local! {
    // SIGTERMs stop_child sent on this thread (each test runs on its own).
    static SIGTERMS_SENT: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

/// SIGTERM first on Unix, so the daemon shuts down as under `systemctl stop`;
/// SIGKILL after STOP_GRACE. Windows has no SIGTERM: TerminateProcess, as before.
/// Always reaps, or the child stays a zombie for as long as this process lives.
fn stop_child(child: &mut Child) {
    // A child try_wait() already reaped (it exited during wait_for_daemon, for
    // one) gets no signal: its pid may belong to another process by now. Found
    // by review on 15/12/2026; std's Child::kill() makes the same check.
    if let Ok(Some(_)) = child.try_wait() {
        return;
    }
    #[cfg(unix)]
    {
        #[cfg(test)]
        SIGTERMS_SENT.with(|c| c.set(c.get() + 1));
        // SAFETY: kill(2) on a pid this process spawned and has not reaped yet
        // (checked just above), so the pid cannot have been reused.
        unsafe {
            libc::kill(child.id() as libc::pid_t, libc::SIGTERM);
        }
        let start = std::time::Instant::now();
        while start.elapsed() < STOP_GRACE {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }
    let _ = child.kill();
    let _ = child.wait();
}

/// Reads the "dashboard_api listening on http://127.0.0.1:<port>" line, but
/// bounded: read_line() has no timeout of its own, so a sidecar that wedges
/// during BGE/ChromaDB init would otherwise hang this (pre-window) startup
/// forever with nothing on screen. The reader thread is left parked on a
/// timeout; the caller's kill() closes the pipe, which unblocks and ends it.
fn read_sidecar_port(child: &mut Child) -> Result<u16, SidecarError> {
    let stdout = child.stdout.take().ok_or(SidecarError::NoStdout)?;
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stdout);
        let mut first_line = String::new();
        let _ = tx.send(reader.read_line(&mut first_line).map(|_| first_line));
    });

    let first_line = match rx.recv_timeout(SIDECAR_STARTUP_TIMEOUT) {
        Ok(Ok(line)) => line,
        Ok(Err(e)) => return Err(SidecarError::ReadFailed(e)),
        Err(_) => return Err(SidecarError::StartupTimeout),
    };

    first_line
        .trim()
        .rsplit(':')
        .next()
        .and_then(|p| p.parse().ok())
        .ok_or(SidecarError::PortUnparseable(first_line))
}

#[tauri::command]
fn get_api_port(state: State<SidecarState>) -> u16 {
    state.port
}

#[tauri::command]
fn get_api_token(state: State<SidecarState>) -> String {
    state.token.clone()
}

#[tauri::command]
fn get_instance_owner(state: State<SidecarState>) -> String {
    state.owner.to_string()
}

#[tauri::command]
fn minimize_window(window: tauri::Window) {
    let _ = window.minimize();
}

#[tauri::command]
fn toggle_maximize_window(window: tauri::Window) {
    if let Ok(is_maximized) = window.is_maximized() {
        if is_maximized {
            let _ = window.unmaximize();
        } else {
            let _ = window.maximize();
        }
    }
}

#[tauri::command]
fn close_window(window: tauri::Window) {
    let _ = window.close();
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Works around a WebKitGTK + NVIDIA + Wayland crash observed directly on
    // this project's dev machine ("Error 71: Protocol error dispatching to
    // Wayland display", the whole process dying within ~1s of window creation).
    // WEBKIT_DISABLE_COMPOSITING_MODE=1 also "fixes" the crash but forces a
    // software-rendering fallback that broke this app's flexbox layout (the
    // sidebar silently failed to render) — confirmed by A/B testing both
    // combinations directly. DMABUF-only avoids the crash without that
    // regression. Must be set before the webview is created, so this runs
    // first thing in run(), not conditionally on the platform: harmless on
    // setups that don't need it, matching the standard Tauri-on-Linux advice
    // for this exact NVIDIA/Wayland crash class.
    #[cfg(target_os = "linux")]
    unsafe {
        std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
    }

    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            get_api_port,
            get_api_token,
            get_instance_owner,
            minimize_window,
            toggle_maximize_window,
            close_window
        ])
        .setup(|app| {
            // The daemon serving these routes is the normal case; the sidecar
            // is what happens when there is no daemon to ask.
            if let Some(port) = daemon_dashboard_port() {
                app.manage(SidecarState {
                    port,
                    owner: "external",
                    token: read_server_token(),
                    child: Mutex::new(None),
                });
                return Ok(());
            }
            // No daemon: this app becomes the instance. DELEGATION_CORE_APP_PANEL_ONLY
            // keeps the older behaviour (the API-only process) for a machine that
            // must not run a second MCP server.
            let daemon = if panel_only_requested(std::env::var_os("DELEGATION_CORE_APP_PANEL_ONLY").as_deref()) {
                Err(SidecarError::PanelOnlyRequested)
            } else {
                spawn_daemon()
            };
            match daemon {
                Ok((port, child)) => {
                    app.manage(SidecarState {
                        port,
                        owner: "app",
                        token: read_server_token(),
                        child: Mutex::new(Some(child)),
                    });
                    return Ok(());
                }
                Err(e) => {
                    eprintln!("daemon not started, falling back to the panel-only process: {}", e.user_message());
                    e.log_details();
                }
            }
            match spawn_dashboard_api() {
                Ok((port, child)) => {
                    // After the spawn on purpose: the sidecar generates the token
                    // on first start, and prints its port only once that is done.
                    app.manage(SidecarState {
                        port,
                        owner: "app-panel-only",
                        token: read_server_token(),
                        child: Mutex::new(Some(child)),
                    });
                    Ok(())
                }
                Err(e) => {
                    e.log_details();
                    // blocking_show() waits for the user to dismiss the dialog
                    // before returning — no window exists yet at this point, so
                    // there's nothing else to keep alive; exit right after.
                    app.dialog()
                        .message(e.user_message())
                        .title("delegation-core Dashboard")
                        .kind(MessageDialogKind::Error)
                        .blocking_show();
                    std::process::exit(1);
                }
            }
        })
        .on_window_event(|window, event| {
            // Kill the sidecar when the window closes — otherwise it's an
            // orphaned process every time the dashboard is closed.
            if let tauri::WindowEvent::Destroyed = event {
                let state = window.state::<SidecarState>();
                let taken = state.child.lock().unwrap().take();
                if let Some(mut child) = taken {
                    // The daemon or the API-only process this app started;
                    // a daemon found running is never in `child`.
                    stop_child(&mut child);
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}


#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    /// Hands out `step` bytes per read(), as a TCP stream may.
    struct Dribble<'a> {
        data: &'a [u8],
        step: usize,
    }

    impl Read for Dribble<'_> {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            let n = self.step.min(self.data.len()).min(buf.len());
            buf[..n].copy_from_slice(&self.data[..n]);
            self.data = &self.data[n..];
            Ok(n)
        }
    }

    fn status_of(data: &[u8], step: usize) -> Option<String> {
        read_status_line(&mut Dribble { data, step })
    }

    #[test]
    fn status_line_survives_every_split_of_the_stream() {
        let wire = b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{}";
        for step in 1..=wire.len() {
            let line = status_of(wire, step).unwrap_or_default();
            assert!(status_line_is_200(&line), "step {step}: {line:?}");
        }
    }

    #[test]
    fn a_401_or_garbage_is_not_the_daemon() {
        let denied = status_of(b"HTTP/1.0 401 Unauthorized\r\n\r\n", 3).unwrap();
        assert!(!status_line_is_200(&denied));
        assert!(status_of(b"SSH-2.0-OpenSSH_9.9\r\n", 5).is_some_and(|l| !status_line_is_200(&l)));
    }

    #[test]
    fn no_newline_never_counts_and_does_not_read_forever() {
        assert_eq!(status_of(&[b'x'; 10_000], 64), None);
        assert_eq!(status_of(b"HTTP/1.0 200 OK", 4), None); // closed before the line ended
    }

    /// The real probe against a socket that answers in pieces with pauses, and
    /// that checks the bearer header actually arrived on the wire.
    #[test]
    fn daemon_answers_with_a_fragmented_reply_and_sends_the_token() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let mut req = [0u8; 1024];
            let n = conn.read(&mut req).unwrap();
            let got = String::from_utf8_lossy(&req[..n]).to_string();
            let authed = got.contains("Authorization: Bearer s3cret\r\n");
            let reply: &[&[u8]] = if authed {
                &[b"HTTP/1.", b"0 2", b"00 OK\r\n\r\n{}"]
            } else {
                &[b"HTTP/1.0 401 Unauthorized\r\n\r\n"]
            };
            for part in reply {
                conn.write_all(part).unwrap();
                conn.flush().unwrap();
                std::thread::sleep(Duration::from_millis(40));
            }
            authed
        });
        assert!(daemon_answers(port, "s3cret"));
        assert!(server.join().unwrap());
    }

    #[cfg(unix)]
    fn sleeper() -> Child {
        Command::new("sleep").arg("30").spawn().unwrap()
    }

    #[cfg(unix)]
    #[test]
    fn wait_for_daemon_returns_at_once_when_the_child_exits() {
        let mut child = Command::new("sh").args(["-c", "exit 3"]).spawn().unwrap();
        let start = std::time::Instant::now();
        let r = wait_for_daemon(&mut child, 1, Duration::from_secs(30), || "t".to_string());
        assert!(matches!(r, Err(SidecarError::DaemonExited(Some(3)))));
        assert!(start.elapsed() < Duration::from_secs(5));
    }

    /// The port stays bound for the whole test: a port released here was taken
    /// by another test's listener in 3 of 10 parallel runs (15/12/2026), so a
    /// "free" port is not something a parallel test can count on. A listener
    /// that never accepts takes the connection into its backlog and never
    /// answers, which is the wedged start this guards against.
    #[cfg(unix)]
    #[test]
    fn wait_for_daemon_times_out_when_nothing_answers() {
        let mute = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = mute.local_addr().unwrap().port();
        let mut child = sleeper();
        let r = wait_for_daemon(&mut child, port, Duration::from_millis(600), || "t".to_string());
        assert!(matches!(r, Err(SidecarError::StartupTimeout)));
        stop_child(&mut child);
    }

    /// The token appears in config.json only after the daemon's first start:
    /// the wait keeps reading it, and a panel answering with it ends the wait.
    #[cfg(unix)]
    #[test]
    fn wait_for_daemon_reads_the_token_again_until_the_panel_answers() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let mut req = [0u8; 1024];
            let n = conn.read(&mut req).unwrap();
            let ok = String::from_utf8_lossy(&req[..n]).contains("Authorization: Bearer novo\r\n");
            conn.write_all(if ok { b"HTTP/1.0 200 OK\r\n\r\n{}" } else { b"HTTP/1.0 401 No\r\n\r\n" }).unwrap();
        });
        let calls = std::cell::Cell::new(0);
        let mut child = sleeper();
        let r = wait_for_daemon(&mut child, port, Duration::from_secs(10), || {
            calls.set(calls.get() + 1);
            if calls.get() < 3 { String::new() } else { "novo".to_string() }
        });
        assert!(r.is_ok());
        assert!(calls.get() >= 3);
        server.join().unwrap();
        stop_child(&mut child);
    }

    /// SIGTERM first: a child that exits on it is reaped well before STOP_GRACE.
    #[cfg(unix)]
    #[test]
    fn stop_child_terminates_and_reaps() {
        let mut child = sleeper();
        let start = std::time::Instant::now();
        stop_child(&mut child);
        assert!(start.elapsed() < Duration::from_secs(3));
        assert!(child.try_wait().unwrap().is_some());
    }

    /// A child already reaped gets no signal: its pid may have been reused.
    #[cfg(unix)]
    #[test]
    fn stop_child_does_not_signal_a_child_already_reaped() {
        let mut child = Command::new("true").spawn().unwrap();
        child.wait().unwrap();
        SIGTERMS_SENT.with(|c| c.set(0));
        stop_child(&mut child);
        assert_eq!(SIGTERMS_SENT.with(|c| c.get()), 0);
        let mut live = sleeper();
        stop_child(&mut live);
        assert_eq!(SIGTERMS_SENT.with(|c| c.get()), 1);
    }

    #[test]
    fn panel_only_reads_the_value_not_just_its_presence() {
        use std::ffi::OsStr;
        assert!(!panel_only_requested(None));
        for off in ["", "0", "false", "No", " off "] {
            assert!(!panel_only_requested(Some(OsStr::new(off))), "{off:?}");
        }
        for on in ["1", "true", "yes"] {
            assert!(panel_only_requested(Some(OsStr::new(on))), "{on:?}");
        }
    }

    #[test]
    fn missing_config_is_noconfig_and_port_zero_is_paneloff() {
        let dir = std::env::temp_dir().join(format!("cfg-port-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let cfg = dir.join("config.json");
        let _ = std::fs::remove_file(&cfg);
        assert!(matches!(config_dashboard_port_at(&cfg), Err(SidecarError::NoConfig)));
        std::fs::write(&cfg, r#"{"dashboard_port": 0}"#).unwrap();
        assert!(matches!(config_dashboard_port_at(&cfg), Err(SidecarError::PanelOff)));
        std::fs::write(&cfg, r#"{"server_token": "x"}"#).unwrap();
        assert!(matches!(config_dashboard_port_at(&cfg), Ok(8788)));
        std::fs::write(&cfg, r#"{"dashboard_port": 9123}"#).unwrap();
        assert!(matches!(config_dashboard_port_at(&cfg), Ok(9123)));
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// The daemon gets SIGTERM, so its atexit handlers (the services it
    /// supervises) run: a child that traps it leaves a mark.
    #[cfg(unix)]
    #[test]
    fn stop_child_sends_sigterm_before_any_kill() {
        let dir = std::env::temp_dir().join(format!("stop-child-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let mark = dir.join("term");
        let _ = std::fs::remove_file(&mark);
        let script = format!("trap 'echo term > {}; exit 0' TERM; sleep 30 & wait", mark.display());
        let mut child = Command::new("sh").args(["-c", &script]).spawn().unwrap();
        std::thread::sleep(Duration::from_millis(300));
        stop_child(&mut child);
        assert!(mark.exists(), "the child never saw SIGTERM");
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// The real path, with a real daemon: spawn_daemon() starts
    /// `python -m delegation_core run`, waits for its panel, and the daemon says
    /// through /api/instancia that this process started it. Needs a prepared
    /// throwaway HOME (delegation_core.test_drive.preparar, dashboard_port set)
    /// in DC_TEST_APP_HOME and the Python in DELEGATION_CORE_PYTHON, so it is
    /// ignored by default: `cargo test -- --ignored spawn_daemon_real`.
    #[test]
    #[ignore]
    fn spawn_daemon_real_starts_the_daemon_that_the_app_owns() {
        let Ok(home) = std::env::var("DC_TEST_APP_HOME") else {
            panic!("DC_TEST_APP_HOME is not set");
        };
        // SAFETY: this ignored test runs alone (it is selected by name), so no
        // other thread reads the environment while it changes.
        unsafe {
            std::env::set_var("HOME", &home);
            std::env::set_var("USERPROFILE", &home);
        }
        assert!(daemon_dashboard_port().is_none(), "a daemon already answers in this HOME");
        let (port, mut child) = match spawn_daemon() {
            Ok(v) => v,
            Err(e) => {
                e.log_details();
                panic!("spawn_daemon failed: {}", e.user_message());
            }
        };
        let token = read_server_token();
        let mut conn = std::net::TcpStream::connect(("127.0.0.1", port)).unwrap();
        conn.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
        write!(
            conn,
            "GET /api/instancia HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n\r\n"
        )
        .unwrap();
        let mut raw = String::new();
        conn.read_to_string(&mut raw).unwrap();
        let body = &raw[raw.find("\r\n\r\n").unwrap() + 4..];
        let d: serde_json::Value = serde_json::from_str(body).unwrap();
        eprintln!("instancia: modo={} dono={} ppid={} pid={}", d["modo"], d["dono"], d["ppid"], d["pid"]);
        assert_eq!(d["modo"], "daemon");
        assert_eq!(d["dono"], "app");
        assert_eq!(d["ppid"].as_u64(), Some(std::process::id() as u64));
        assert_eq!(d["pid"].as_u64(), Some(child.id() as u64));
        let start = std::time::Instant::now();
        stop_child(&mut child);
        eprintln!("stopped in {} ms", start.elapsed().as_millis());
        assert!(child.try_wait().unwrap().is_some());
        assert!(!daemon_answers(port, &token), "the panel still answers after the stop");
    }

    /// Only the positive case: asserting that a just-released port is free
    /// failed in 3 of 10 parallel runs (another test's bind took it) and in 0
    /// of 20 runs alone (15/12/2026).
    #[test]
    fn port_in_use_sees_a_listener() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        assert!(port_in_use(port));
    }

    #[test]
    fn daemon_answers_is_false_for_a_wrong_token() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let mut req = [0u8; 1024];
            let _ = conn.read(&mut req).unwrap();
            conn.write_all(b"HTTP/1.0 401 Unauthorized\r\n\r\n").unwrap();
        });
        assert!(!daemon_answers(port, "wrong"));
        server.join().unwrap();
    }
}

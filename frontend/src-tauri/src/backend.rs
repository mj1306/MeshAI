//! Owns the frozen Python backend process.
//!
//! Packaged, the backend ships as a PyInstaller `onedir` tree under
//! `Resources/mesh-backend/` and this process spawns and supervises it. In a
//! dev checkout the tree is absent, so nothing is spawned and the backend
//! `start.sh` already launched is used instead - which keeps `tauri dev`
//! working exactly as before.

use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};

/// Emitted to every window when the backend stops without being asked to.
pub const EXITED_EVENT: &str = "backend-exited";

/// How often the watcher checks on the child. The console is showing a
/// spinner in the meantime, so this only needs to be quick for a person.
const WATCH_INTERVAL: Duration = Duration::from_millis(500);

#[derive(Default)]
pub struct Backend {
    /// The backend child, if we started one and it is still running.
    child: Mutex<Option<Child>>,
    /// Why it stopped, if it stopped on its own (or never started). Kept
    /// rather than only emitted: a backend that dies within milliseconds of
    /// launch does so before the console has registered its listener, so
    /// the console also asks for this on mount.
    exit: Mutex<Option<BackendExit>>,
}

#[derive(Clone, Serialize)]
pub struct BackendExit {
    /// One sentence for the startup screen.
    pub message: String,
    /// The backend's captured stdout/stderr - the only record of a crash
    /// that happened before its own logging was set up.
    pub log_path: String,
}

fn executable_path(app: &AppHandle) -> Option<PathBuf> {
    let name = if cfg!(windows) {
        "mesh-backend.exe"
    } else {
        "mesh-backend"
    };
    let path = app
        .path()
        .resource_dir()
        .ok()?
        .join("mesh-backend")
        .join(name);
    path.is_file().then_some(path)
}

/// Where package managers put things, for a PATH that launchd doesn't provide.
#[cfg(not(windows))]
const EXTRA_PATH_DIRS: &[&str] = &[
    "/opt/homebrew/bin", // Homebrew on Apple Silicon
    "/usr/local/bin",    // Homebrew on Intel, and most installers
    "/opt/local/bin",    // MacPorts
];
#[cfg(windows)]
const EXTRA_PATH_DIRS: &[&str] = &[];

/// PATH for the backend, extended with the usual package-manager locations.
///
/// A GUI app gets launchd's PATH, which is roughly `/usr/bin:/bin:/usr/sbin:
/// /sbin` plus `/usr/local/bin` - notably *not* `/opt/homebrew/bin`. So on an
/// Apple Silicon machine where Node came from Homebrew, the filesystem MCP
/// server's `npx` is invisible and the server silently doesn't start, even
/// though Node is installed and on PATH in every terminal the user opens.
fn augmented_path() -> Option<String> {
    if EXTRA_PATH_DIRS.is_empty() {
        return None;
    }
    let current = std::env::var("PATH").unwrap_or_default();
    let mut parts: Vec<&str> = current.split(':').filter(|p| !p.is_empty()).collect();
    for dir in EXTRA_PATH_DIRS {
        if !parts.contains(dir) && Path::new(dir).is_dir() {
            parts.push(dir);
        }
    }
    Some(parts.join(":"))
}

/// Record that the backend is down, and tell whichever windows are listening.
fn record_exit(app: &AppHandle, message: String, log_path: &Path) {
    log::error!("{message}");
    let exit = BackendExit {
        message,
        log_path: log_path.display().to_string(),
    };
    if let Ok(mut slot) = app.state::<Backend>().exit.lock() {
        *slot = Some(exit.clone());
    }
    let _ = app.emit(EXITED_EVENT, exit);
}

fn describe(status: ExitStatus) -> String {
    #[cfg(unix)]
    {
        use std::os::unix::process::ExitStatusExt;
        if let Some(signal) = status.signal() {
            return format!("Mesh's engine stopped unexpectedly (signal {signal}).");
        }
    }
    match status.code() {
        Some(code) => format!("Mesh's engine stopped unexpectedly (exit code {code})."),
        None => "Mesh's engine stopped unexpectedly.".to_string(),
    }
}

/// Poll the child until it exits or is taken away by shutdown().
///
/// Without this a crashed backend is invisible: the console just keeps
/// reconnecting its socket behind a "Starting Mesh" spinner that never ends.
fn watch(app: AppHandle, log_path: PathBuf) {
    thread::spawn(move || loop {
        thread::sleep(WATCH_INTERVAL);
        let state = app.state::<Backend>();
        let status = {
            let Ok(mut slot) = state.child.lock() else {
                return;
            };
            // None means shutdown() or a restart took it: not a crash.
            let Some(child) = slot.as_mut() else {
                return;
            };
            match child.try_wait() {
                Ok(None) => continue,
                Ok(Some(status)) => {
                    slot.take();
                    status
                }
                Err(err) => {
                    log::warn!("stopped watching the backend: {err}");
                    return;
                }
            }
        };
        record_exit(&app, describe(status), &log_path);
        return;
    });
}

/// Start the backend, if this is a packaged build.
pub fn spawn(app: &AppHandle) {
    let Some(exe) = executable_path(app) else {
        log::info!("no bundled backend found; assuming a dev backend is already running");
        return;
    };

    // Decide the data directory here rather than letting the backend pick its
    // own, so both sides agree on one location. MESH_DATA_DIR is what
    // src/mesh/paths.py reads.
    let data_dir = match app.path().app_data_dir() {
        Ok(dir) => dir,
        Err(err) => {
            log::error!("cannot resolve the app data dir, backend not started: {err}");
            return;
        }
    };
    let log_dir = data_dir.join("logs");
    let log_path = log_dir.join("backend.out.log");
    if let Err(err) = fs::create_dir_all(&log_dir) {
        record_exit(
            app,
            format!("Mesh couldn't create its log folder: {err}."),
            &log_path,
        );
        return;
    }

    // Keep the last run's output: after a crash, pressing Restart would
    // otherwise truncate the one file that says what went wrong.
    let _ = fs::rename(&log_path, log_dir.join("backend.out.prev.log"));

    // The backend sets up its own structured logging, but anything that kills
    // it beforehand - a missing dylib, an espeak abort, an unparseable .env -
    // only ever reaches stderr, which in a packaged app goes nowhere. This is
    // the file to look at when a shipped build "just doesn't start".
    let mut cmd = Command::new(&exe);
    cmd.env("MESH_DATA_DIR", &data_dir);
    if let Some(path) = augmented_path() {
        cmd.env("PATH", path);
    }
    match File::create(&log_path) {
        Ok(out) => match out.try_clone() {
            Ok(err) => {
                cmd.stdout(Stdio::from(out)).stderr(Stdio::from(err));
            }
            Err(_) => {
                cmd.stdout(Stdio::from(out));
            }
        },
        Err(err) => log::warn!("no backend log file, output will be lost: {err}"),
    }

    match cmd.spawn() {
        Ok(child) => {
            log::info!("backend started (pid {})", child.id());
            let state = app.state::<Backend>();
            if let Ok(mut slot) = state.exit.lock() {
                *slot = None;
            }
            if let Ok(mut slot) = state.child.lock() {
                *slot = Some(child);
            }
            watch(app.clone(), log_path);
        }
        Err(err) => record_exit(
            app,
            format!("Mesh's engine couldn't be started: {err}."),
            &log_path,
        ),
    }
}

/// Stop the backend. Without this the child outlives the window, keeps port
/// 8765 bound, and the next launch finds it taken - the backend has no
/// port-in-use fallback.
pub fn shutdown(app: &AppHandle) {
    // Bound to a local: the State guard borrows it, so it has to outlive the lock.
    let state = app.state::<Backend>();
    let Ok(mut slot) = state.child.lock() else {
        return;
    };
    // Taking it is also what tells watch() this exit was deliberate.
    if let Some(mut child) = slot.take() {
        let _ = child.kill();
        // Reap it, otherwise it lingers as a zombie for our lifetime.
        let _ = child.wait();
        log::info!("backend stopped");
    }
}

/// Why the backend is down, or None while it's running (or in dev, where
/// this process never started one).
#[tauri::command]
pub fn backend_exit(state: State<Backend>) -> Option<BackendExit> {
    state.exit.lock().ok().and_then(|exit| exit.clone())
}

/// Stop the backend if it's still running, and start it again.
#[tauri::command]
pub fn restart_backend(app: AppHandle) {
    shutdown(&app);
    spawn(&app);
}

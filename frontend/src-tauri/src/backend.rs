//! Owns the frozen Python backend process.
//!
//! Packaged, the backend ships as a PyInstaller `onedir` tree under
//! `Resources/mesh-backend/` and this process spawns and supervises it. In a
//! dev checkout the tree is absent, so nothing is spawned and the backend
//! `start.sh` already launched is used instead - which keeps `tauri dev`
//! working exactly as before.

use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use tauri::{AppHandle, Manager};

/// The backend child, if we started one.
#[derive(Default)]
pub struct Backend(Mutex<Option<Child>>);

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
    if let Err(err) = fs::create_dir_all(&log_dir) {
        log::error!("cannot create {}: {err}", log_dir.display());
        return;
    }

    // The backend sets up its own structured logging, but anything that kills
    // it beforehand - a missing dylib, an espeak abort, an unparseable .env -
    // only ever reaches stderr, which in a packaged app goes nowhere. This is
    // the file to look at when a shipped build "just doesn't start".
    let mut cmd = Command::new(&exe);
    cmd.env("MESH_DATA_DIR", &data_dir);
    if let Some(path) = augmented_path() {
        cmd.env("PATH", path);
    }
    match File::create(log_dir.join("backend.out.log")) {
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
            if let Ok(mut slot) = app.state::<Backend>().0.lock() {
                *slot = Some(child);
            }
        }
        Err(err) => log::error!("failed to start backend at {}: {err}", exe.display()),
    }
}

/// Stop the backend. Without this the child outlives the window, keeps port
/// 8765 bound, and the next launch finds it taken - the backend has no
/// port-in-use fallback.
pub fn shutdown(app: &AppHandle) {
    // Bound to a local: the State guard borrows it, so it has to outlive the lock.
    let state = app.state::<Backend>();
    let Ok(mut slot) = state.0.lock() else {
        return;
    };
    if let Some(mut child) = slot.take() {
        let _ = child.kill();
        // Reap it, otherwise it lingers as a zombie for our lifetime.
        let _ = child.wait();
        log::info!("backend stopped");
    }
}

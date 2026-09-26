mod backend;

use std::sync::Mutex;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, State, WebviewWindow};

const MARGIN_X: i32 = 16;
const MARGIN_Y: i32 = 16;
// the widget's visual box inside its padded window (p-4, 220x44)
const WIDGET_INSET: f64 = 16.0;
const WIDGET_W: f64 = 220.0;
const WIDGET_H: f64 = 44.0;

// console bounds from before a handoff, so the window goes back where it was
#[derive(Clone, Copy)]
struct SavedBounds {
  maximized: bool,
  position: PhysicalPosition<i32>,
  size: PhysicalSize<u32>,
}

#[derive(Default)]
struct Handoff(Mutex<Option<SavedBounds>>);

#[derive(Serialize, Clone, Copy)]
struct Rect {
  x: f64,
  y: f64,
  w: f64,
  h: f64,
}

// where the console content sits inside the (possibly expanded) window, and
// where the widget is, both in css px relative to the window's origin
#[derive(Serialize, Clone, Copy)]
struct HandoffFrame {
  from: Rect,
  to: Rect,
}

fn widget_rect(app: &AppHandle, origin: PhysicalPosition<i32>, scale: f64) -> Rect {
  let fallback = Rect { x: 0.0, y: 0.0, w: WIDGET_W, h: WIDGET_H };
  let Some(hud) = app.get_webview_window("hud") else { return fallback };
  let Ok(pos) = hud.outer_position() else { return fallback };
  Rect {
    x: (pos.x - origin.x) as f64 / scale + WIDGET_INSET,
    y: (pos.y - origin.y) as f64 / scale + WIDGET_INSET,
    w: WIDGET_W,
    h: WIDGET_H,
  }
}

// grow the console to the work area so the flight path to the corner is
// inside the window. maximized windows already are; nothing moves for them
fn expand(console: &WebviewWindow, saved: SavedBounds) -> Result<HandoffFrame, String> {
  let scale = console.scale_factor().map_err(|e| e.to_string())?;
  let origin = if saved.maximized {
    saved.position
  } else {
    let monitor = console
      .current_monitor()
      .map_err(|e| e.to_string())?
      .ok_or("no monitor")?;
    let area = monitor.work_area();
    console.set_position(area.position).map_err(|e| e.to_string())?;
    console.set_size(area.size).map_err(|e| e.to_string())?;
    area.position
  };
  let from = Rect {
    x: (saved.position.x - origin.x) as f64 / scale,
    y: (saved.position.y - origin.y) as f64 / scale,
    w: saved.size.width as f64 / scale,
    h: saved.size.height as f64 / scale,
  };
  Ok(HandoffFrame { from, to: widget_rect(console.app_handle(), origin, scale) })
}

fn restore_bounds(console: &WebviewWindow, saved: SavedBounds) -> Result<(), String> {
  if !saved.maximized {
    console.set_position(saved.position).map_err(|e| e.to_string())?;
    console.set_size(saved.size).map_err(|e| e.to_string())?;
  }
  Ok(())
}

#[tauri::command]
fn hud_handoff_begin(window: WebviewWindow, state: State<Handoff>) -> Result<HandoffFrame, String> {
  let saved = SavedBounds {
    maximized: window.is_maximized().map_err(|e| e.to_string())?,
    position: window.outer_position().map_err(|e| e.to_string())?,
    size: window.inner_size().map_err(|e| e.to_string())?,
  };
  *state.0.lock().unwrap() = Some(saved);
  let frame = expand(&window, saved)?;
  // widget window comes up now (transparent) and fades its capsule in near the end of the flight
  if let Some(hud) = window.app_handle().get_webview_window("hud") {
    let _ = hud.show();
    let _ = hud.emit("hud:appear", ());
  }
  Ok(frame)
}

// console has painted its first frame on top of the widget: fade the widget out
#[tauri::command]
fn hud_restore_started(app: AppHandle) -> Result<(), String> {
  if let Some(hud) = app.get_webview_window("hud") {
    let _ = hud.emit("hud:vanish", ());
  }
  Ok(())
}

#[tauri::command]
fn hud_handoff_end(window: WebviewWindow, state: State<Handoff>) -> Result<(), String> {
  window.hide().map_err(|e| e.to_string())?;
  if let Some(saved) = *state.0.lock().unwrap() {
    restore_bounds(&window, saved)?;
  }
  Ok(())
}

// from the widget: bring the console back with the reverse flight
#[tauri::command]
fn show_console(app: AppHandle, state: State<Handoff>) -> Result<(), String> {
  let console = app.get_webview_window("console").ok_or("no console window")?;
  if console.is_visible().map_err(|e| e.to_string())? {
    console.set_focus().map_err(|e| e.to_string())?;
    return Ok(());
  }
  let saved = (*state.0.lock().unwrap()).unwrap_or(SavedBounds {
    maximized: true,
    position: console.outer_position().map_err(|e| e.to_string())?,
    size: console.inner_size().map_err(|e| e.to_string())?,
  });
  let frame = expand(&console, saved)?;
  console.emit("hud:restore", frame).map_err(|e| e.to_string())?;
  console.show().map_err(|e| e.to_string())?;
  console.set_focus().map_err(|e| e.to_string())?;
  Ok(())
}

#[tauri::command]
fn hud_restore_end(window: WebviewWindow, state: State<Handoff>) -> Result<(), String> {
  if let Some(saved) = *state.0.lock().unwrap() {
    restore_bounds(&window, saved)?;
  }
  if let Some(hud) = window.app_handle().get_webview_window("hud") {
    let _ = hud.hide();
  }
  Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  tauri::Builder::default()
    .manage(Handoff::default())
    .manage(backend::Backend::default())
    .invoke_handler(tauri::generate_handler![
      hud_handoff_begin,
      hud_handoff_end,
      show_console,
      hud_restore_started,
      hud_restore_end,
      backend::backend_exit,
      backend::restart_backend
    ])
    .setup(|app| {
      // Registered in release too: without it, a packaged build that fails
      // to start its backend gives no clue anywhere.
      app.handle().plugin(
        tauri_plugin_log::Builder::default()
          .level(log::LevelFilter::Info)
          .target(tauri_plugin_log::Target::new(
            tauri_plugin_log::TargetKind::LogDir {
              file_name: Some("mesh-app".into()),
            },
          ))
          .target(tauri_plugin_log::Target::new(
            tauri_plugin_log::TargetKind::Stdout,
          ))
          .build(),
      )?;

      backend::spawn(app.handle());

      if let Some(window) = app.get_webview_window("hud") {
        if let Ok(Some(monitor)) = window.primary_monitor() {
          let screen_size = monitor.size();
          let window_size = window.outer_size().unwrap_or(tauri::PhysicalSize {
            width: 340,
            height: 220,
          });
          let x = screen_size.width as i32 - window_size.width as i32 - MARGIN_X;
          let y = MARGIN_Y;
          let _ = window.set_position(PhysicalPosition::new(x, y));
        }
        // only shown while the console is minimized into it
        let _ = window.hide();
      }

      Ok(())
    })
    .on_window_event(|window, event| {
      // with the widget hidden, closing the console would leave a windowless
      // process running; treat it as quit
      if window.label() == "console" {
        if let tauri::WindowEvent::CloseRequested { .. } = event {
          window.app_handle().exit(0);
        }
      }
    })
    .build(tauri::generate_context!())
    .expect("error while building tauri application")
    // RunEvent::Exit covers every quit path - closing the console, Cmd+Q, the
    // Dock menu - so the backend is torn down once, here, rather than in each.
    .run(|app, event| {
      if let tauri::RunEvent::Exit = event {
        backend::shutdown(app);
      }
    });
}

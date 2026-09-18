use tauri::{Manager, PhysicalPosition, PhysicalSize};

const HUD_MARGIN_Y: i32 = 16;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  tauri::Builder::default()
    .setup(|app| {
      if cfg!(debug_assertions) {
        app.handle().plugin(
          tauri_plugin_log::Builder::default()
            .level(log::LevelFilter::Info)
            .build(),
        )?;
      }

      // Frameless macOS windows often ignore `center` / `maximized` in tauri.conf.
      // Fill the monitor work area (below the menu bar) edge-to-edge.
      if let Some(window) = app.get_webview_window("console") {
        if let Ok(Some(monitor)) = window.current_monitor().or_else(|_| window.primary_monitor()) {
          let area = monitor.work_area();
          let _ = window.set_size(PhysicalSize::new(area.size.width, area.size.height));
          let _ = window.set_position(PhysicalPosition::new(area.position.x, area.position.y));
        } else {
          let _ = window.center();
          let _ = window.maximize();
        }
      }

      // Status capsule stays hidden at launch — console is the primary surface.
      // Position it anyway so a later show() lands at top-center, not over the
      // console close button.
      if let Some(window) = app.get_webview_window("hud") {
        if let Ok(Some(monitor)) = window.primary_monitor() {
          let screen_size = monitor.size();
          let window_size = window.outer_size().unwrap_or(PhysicalSize {
            width: 340,
            height: 220,
          });
          let x = (screen_size.width as i32 - window_size.width as i32) / 2;
          let y = HUD_MARGIN_Y;
          let _ = window.set_position(PhysicalPosition::new(x, y));
        }
        let _ = window.hide();
      }

      Ok(())
    })
    .run(tauri::generate_context!())
    .expect("error while running tauri application");
}

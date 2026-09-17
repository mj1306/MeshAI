use tauri::{Manager, PhysicalPosition};

const MARGIN_X: i32 = 16;
const MARGIN_Y: i32 = 16;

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
        let _ = window.show();
      }

      Ok(())
    })
    .run(tauri::generate_context!())
    .expect("error while running tauri application");
}

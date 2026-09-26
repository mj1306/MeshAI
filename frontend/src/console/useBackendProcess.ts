import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

// The packaged app's backend is a child process of this one (see
// src-tauri/src/backend.rs). If it dies, its socket just stops answering and
// the console would otherwise sit on "Starting Mesh" forever; the Rust side
// notices the exit and says so here.

export interface BackendExit {
  message: string;
  log_path: string;
}

const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export function useBackendProcess() {
  const [exit, setExit] = useState<BackendExit | null>(null);

  useEffect(() => {
    if (!inTauri) return;
    let live = true;
    // Asked as well as listened for: a backend that dies at launch does so
    // before this listener exists.
    invoke<BackendExit | null>("backend_exit")
      .then((found) => {
        if (live && found) setExit(found);
      })
      .catch(() => {});
    const unlisten = listen<BackendExit>("backend-exited", (event) => setExit(event.payload));
    return () => {
      live = false;
      unlisten.then((stop) => stop()).catch(() => {});
    };
  }, []);

  const restart = useCallback(async () => {
    setExit(null);
    await invoke("restart_backend");
  }, []);

  return { exit, restart };
}

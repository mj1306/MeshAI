#!/usr/bin/env bash
# Starts the Mesh backend and frontend together. Ctrl+C stops both.
set -e

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

cleanup() {
  trap - EXIT INT TERM  # run only once, regardless of which signal triggered this
  echo "Stopping..."
  [[ -n "$BACKEND_PID" ]] && kill "$BACKEND_PID" 2>/dev/null
  [[ -n "$FRONTEND_PID" ]] && kill "$FRONTEND_PID" 2>/dev/null
  wait 2>/dev/null
}
trap cleanup EXIT INT TERM

uv sync
(cd frontend && npm install --no-audit --no-fund --loglevel=error)

echo "Starting Mesh backend..."
uv run python -m mesh &
BACKEND_PID=$!

echo "Starting Mesh frontend..."
(cd frontend && npx tauri dev) &
FRONTEND_PID=$!

wait

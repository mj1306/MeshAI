"""
CI check: the real entrypoint (`python -m mesh`) starts up cleanly.

Launches Mesh exactly as start.sh does and watches logs/mesh.jsonl for
every startup milestone - STT and TTS models loaded, HUD server up,
every MCP server connected, mesh_ready - then shuts it down. Fails on
any error-level log line, any traceback on stderr, an unexpected
warning, or the process dying before it's ready.

What it deliberately can't cover: a real conversation. The wake word
is disabled (no microphone on a runner) and the LLM key is a dummy, so
the startup greeting is expected to fail - that one warning is
allowed. Everything up to that point is the real thing.

  uv run python scripts/ci/startup_smoke.py [--timeout 180]
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
LOG_PATH = REPO_ROOT / "logs" / "mesh.jsonl"
CONFIG_PATH = REPO_ROOT / "config" / "mcp_servers.yaml"

CI_ENV = {
    "WAKE_WORD_ENABLED": "false",   # no microphone to listen on
    "LLM_PROVIDER": "claude",
    "ANTHROPIC_API_KEY": "ci-dummy-key",  # greeting fails fast and predictably
    "HUD_SERVER_ENABLED": "true",
    "MCP_SKIP_REMOTE": "true",      # nobody here to complete a Google login
    "HF_HUB_VERBOSITY": "error",    # the Whisper download nags about having no HF token
    "PYTHONUNBUFFERED": "1",
}

REQUIRED_EVENTS = [
    "stt_device_selected",
    "tts_providers_selected",
    "hud_server_started",
    "mesh_ready",
]

ALLOWED_WARNINGS = {"greeting_failed"}
# Third-party warnings that land in the log under their message text and
# say nothing about Mesh: the HF Hub asking for a token on a runner.
ALLOWED_WARNING_PREFIXES = ("Warning: You are sending unauthenticated requests to the HF Hub",)
# Emitted after the greeting attempt; seeing either means startup ran
# through to the conversation loop.
GREETING_OUTCOMES = {"greeting_complete", "greeting_failed"}


def read_new_lines(path: Path, offset: int) -> tuple[list[dict], int]:
    if not path.exists():
        return [], offset
    with path.open("rb") as f:
        f.seek(offset)
        raw = f.read()
    records = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records, offset + len(raw)


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=180, help="seconds to wait for mesh_ready")
    args = parser.parse_args()

    expected_servers = set(yaml.safe_load(CONFIG_PATH.read_text())["servers"])
    LOG_PATH.parent.mkdir(exist_ok=True)
    offset = LOG_PATH.stat().st_size if LOG_PATH.exists() else 0

    stderr_path = REPO_ROOT / "logs" / "ci_startup_stderr.txt"
    env = {**os.environ, **CI_ENV}
    with stderr_path.open("wb") as stderr_file:
        proc = subprocess.Popen(
            [sys.executable, "-m", "mesh"],
            cwd=REPO_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
        )

        seen: set[str] = set()
        connected: set[str] = set()
        skipped: set[str] = set()
        problems: list[str] = []
        deadline = time.monotonic() + args.timeout
        started = time.monotonic()
        greeting_done = False

        try:
            while time.monotonic() < deadline:
                records, offset = read_new_lines(LOG_PATH, offset)
                for rec in records:
                    event = rec.get("event", "")
                    level = rec.get("level", "info")
                    if event == "mcp_server_connected":
                        connected.add(rec.get("server", "?"))
                    elif event == "mcp_server_skipped":
                        skipped.add(rec.get("server", "?"))
                    elif event == "mcp_server_unavailable":
                        problems.append(f"remote server failed to connect: {rec.get('server')} - {rec.get('error', '')}")
                    if event in REQUIRED_EVENTS and event not in seen:
                        seen.add(event)
                        print(f"  {time.monotonic() - started:5.1f}s  {event}")
                    if event in GREETING_OUTCOMES:
                        greeting_done = True
                    if level == "error" or event == "turn_failed":
                        problems.append(f"{level}: {event} {rec.get('error', '')}".strip())
                    elif (
                        level == "warning"
                        and event not in ALLOWED_WARNINGS
                        and not event.startswith(ALLOWED_WARNING_PREFIXES)
                    ):
                        problems.append(f"unexpected warning: {event} {rec.get('error', '')}".strip())

                if proc.poll() is not None:
                    problems.append(f"process exited early with code {proc.returncode}")
                    break
                if "mesh_ready" in seen and greeting_done:
                    break
                time.sleep(0.5)
        finally:
            stop(proc)

    stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
    if "Traceback (most recent call last)" in stderr_text:
        problems.append("traceback on stderr (see tail below)")

    missing_events = [e for e in REQUIRED_EVENTS if e not in seen]
    missing_servers = sorted(expected_servers - skipped - connected)
    if missing_events:
        problems.append(f"never saw: {missing_events}")
    if missing_servers:
        problems.append(f"MCP servers never connected: {missing_servers}")
    if "mesh_ready" in seen and not greeting_done:
        problems.append("reached mesh_ready but the greeting never completed or failed")

    print(f"\nMCP servers connected: {sorted(connected)}")
    if skipped:
        print(f"remote servers skipped (MCP_SKIP_REMOTE): {sorted(skipped)}")
    if problems:
        print("\nFAIL:")
        for p in problems:
            print(f"  - {p}")
        tail = "\n".join(stderr_text.splitlines()[-40:])
        if tail:
            print(f"\n--- stderr tail ---\n{tail}")
        return 1

    print(f"\nstartup OK in {time.monotonic() - started:.1f}s "
          f"(models loaded, HUD server up, {len(connected)} MCP servers, greeting attempted)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

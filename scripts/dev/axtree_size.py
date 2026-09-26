"""
Dev tool: what a page costs the model in each browser_snapshot mode.

For each URL, prints the accessibility tree's node count and the rough
token count of the raw CDP JSON, the full rendering, and the interactive
rendering (the default). Tokens are estimated at four characters each.

  uv run python scripts/dev/axtree_size.py https://github.com https://news.ycombinator.com

A local .html file is served over http for the run. --dump saves the raw
tree of the (single) page given - how the CI fixture is regenerated:

  uv run python scripts/dev/axtree_size.py --dump scripts/ci/fixtures/axtree_probe.json \\
      scripts/ci/fixtures/axtree_probe.html

Runs its own headless Chrome on a throwaway profile, so Mesh's real
browser profile is never touched.
"""
import argparse
import asyncio
import functools
import http.server
import json
import sys
import tempfile
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

from mcp_servers.browser.axtree import RefTable, approx_tokens, render_full, render_interactive  # noqa: E402
from mcp_servers.browser.chrome import Browser  # noqa: E402


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


def _serve(directory: Path) -> int:
    handler = functools.partial(_QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


def _resolve(target: str) -> str:
    path = Path(target)
    if path.suffix == ".html" and path.exists():
        port = _serve(path.resolve().parent)
        return f"http://127.0.0.1:{port}/{path.name}"
    return target


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("targets", nargs="+", help="URLs or local .html files")
    parser.add_argument("--dump", type=Path, help="save the raw AX nodes of the one page given")
    args = parser.parse_args()
    if args.dump and len(args.targets) != 1:
        parser.error("--dump takes exactly one page")

    # Chrome may still be flushing its profile as it exits
    with tempfile.TemporaryDirectory(prefix="mesh-axtree-", ignore_cleanup_errors=True) as profile:
        browser = Browser(Path(profile), headless=True)
        rows = []
        try:
            for target in args.targets:
                url = _resolve(target)
                await browser.navigate(url)
                # let late-loading content settle, as a model's snapshot would
                await asyncio.sleep(1.0)
                _, final_url, nodes = await browser.raw_tree()
                if args.dump:
                    # how each name was computed is bulky and never rendered
                    slim = [
                        {**n, "name": {k: v for k, v in n["name"].items() if k != "sources"}}
                        if "name" in n else n
                        for n in nodes
                    ]
                    args.dump.parent.mkdir(parents=True, exist_ok=True)
                    args.dump.write_text(json.dumps(slim, indent=1) + "\n", encoding="utf-8")
                    print(f"saved {len(nodes)} nodes from {final_url} to {args.dump}")
                raw = approx_tokens(json.dumps(nodes))
                # uncapped, so the comparison shows what the whole tree really costs
                full = render_full(nodes, RefTable(), max_chars=10**9)
                interactive = render_interactive(nodes, RefTable())
                rows.append((
                    target, len(nodes), raw, approx_tokens(full.text),
                    approx_tokens(interactive.text), interactive.elements, interactive.shown,
                ))
        finally:
            try:
                await browser._send("Browser.close")
            except Exception:  # noqa: BLE001 - it's going away either way
                pass
            browser.close_soon()
            await asyncio.sleep(1.0)

    print(f"\n{'page':<44} {'nodes':>6} {'raw json':>9} {'full':>7} {'interactive':>12} {'saved':>6}")
    for target, nodes, raw, full, inter, elements, shown in rows:
        saved = f"{100 * (1 - inter / full):.0f}%" if full else "-"
        note = f"  ({shown} of {elements} controls listed)" if shown < elements else ""
        print(f"{target[:44]:<44} {nodes:>6} {raw:>9} {full:>7} {inter:>12} {saved:>6}{note}")
    print("\ntoken counts are estimates (characters / 4); 'full' is uncapped here (the tool cuts it"
          "\noff at 15k characters); 'saved' is interactive (the default) vs full")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

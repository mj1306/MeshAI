"""
CI check: the browser tools' accessibility-tree renderer, without Chrome.

Renders a real tree Chrome produced for fixtures/axtree_probe.html (a login
form, a select, a password field, duplicates, an unnamed button, an iframe)
and checks what the model would be shown. To regenerate the fixture after
changing the page:

  uv run python scripts/dev/axtree_size.py --dump scripts/ci/fixtures/axtree_probe.json \\
      scripts/ci/fixtures/axtree_probe.html

  uv run python scripts/ci/axtree_check.py
"""
import itertools
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcp_servers.browser.axtree import RefTable, render_full, render_interactive  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "axtree_probe.json"
_REF = re.compile(r"^\s*(e\d+) ", re.MULTILINE)

failures: list[str] = []


def check(condition: bool, what: str) -> None:
    print(f"  {'ok  ' if condition else 'FAIL'} {what}")
    if not condition:
        failures.append(what)


def main() -> int:
    nodes = json.loads(FIXTURE.read_text(encoding="utf-8"))
    backend_ids = {n["backendDOMNodeId"] for n in nodes if "backendDOMNodeId" in n}

    refs = RefTable()
    snap = render_interactive(nodes, refs, header="Page: Probe page")
    text = snap.text
    print(text, end="\n\n")

    check(text.startswith("Page: Probe page\n"), "header comes first")
    check('textbox "Email" value="ada@example.com"' in text, "text field shows its label and value")
    check('textbox "Password" value=(hidden)' in text, "password value is hidden")
    check("hunter2" not in text and "•" not in text, "no trace of the password or its length")
    check('combobox "Country" value="Japan" (collapsed, 3 options)' in text,
          "select shows its value and option count")
    check('option "Canada"' not in text, "a select's options are not listed one by one")
    check('checkbox "Remember me" (checked)' in text, "checkbox state is shown")
    check('button "Disabled thing" (disabled)' in text, "disabled state is shown")
    check('## form "Login"' in text and '## navigation "Primary"' in text, "landmark sections label the groups")
    check("## main › More" in text, "top-level headings label sections")
    check('textbox "Rich editor"' in text, "contenteditable counts as a text field")
    check('button "Custom widget"' in text, "ARIA widgets are included")
    check("Welcome back" not in text, "prose is left out of the interactive view")
    check(text.count('link "Docs"') == 1, "consecutive duplicate links are collapsed")
    check("(left out: 1 unnamed, 1 repeated)" in text, "skipped controls are counted")
    check("(1 embedded frame not read)" in text, "unread iframes are mentioned")

    shown_refs = _REF.findall(text)
    check(len(shown_refs) == snap.shown == 17, "every listed element has a ref")
    check(all(refs.get(r) and refs.get(r).backend_id in backend_ids for r in shown_refs),
          "refs resolve to DOM nodes from the tree")
    check(refs.get("E3") is not None and refs.get(" e3 ") is not None, "refs are forgiving about case and spaces")

    again = render_interactive(nodes, refs).text
    check(_REF.findall(again) == shown_refs, "the same element keeps its ref across snapshots")
    refs.clear()
    after_nav = _REF.findall(render_interactive(nodes, refs).text)
    check(not set(after_nav) & set(shown_refs), "after navigation, old refs are never reused")
    check(refs.get(shown_refs[0]) is None, "an old ref no longer resolves")

    shared = itertools.count(1)
    tab_one, tab_two = RefTable(shared), RefTable(shared)
    one = set(_REF.findall(render_interactive(nodes, tab_one).text))
    two = set(_REF.findall(render_interactive(nodes, tab_two).text))
    check(not one & two and tab_two.get(next(iter(one))) is None,
          "tabs sharing a counter never hand out the same ref")

    queried = render_interactive(nodes, RefTable(), query="REMEMBER").text
    check('checkbox "Remember me"' in queried and "Email" not in queried, "query keeps only matches")
    check("No elements match" in render_interactive(nodes, RefTable(), query="zzz").text,
          "a query with no matches says so")
    limited = render_interactive(nodes, RefTable(), limit=3)
    check(limited.shown == 3 and "(showing 3 of 17" in limited.text, "limit caps the list and says how many exist")
    capped = render_interactive(nodes, RefTable(), max_chars=200)
    check(capped.truncated and len(capped.text) <= 200, "output stays under max_chars")

    full = render_full(nodes, RefTable()).text
    check("Welcome back" in full and 'heading "Sign in to Probe" (level 1)' in full,
          "full view includes text and headings")
    check("hunter2" not in full and "•" not in full, "full view hides the password too")
    check(len(text) < len(full), "interactive view is smaller than the full tree")

    if failures:
        print(f"\nFAIL: {len(failures)} check(s) failed")
        return 1
    print(f"\nall checks passed ({len(text)} chars interactive vs {len(full)} full, {len(nodes)} nodes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

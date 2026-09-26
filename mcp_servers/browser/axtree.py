"""Turns Chrome's accessibility tree into compact text the model can act on.

Input is the node list from CDP's Accessibility.getFullAXTree. Pure
functions, no Chrome needed, so they're checked in CI against a saved tree
(scripts/ci/axtree_check.py).

Two renderings:
- interactive: only what can be clicked, typed into or chosen, flat, under
  one-line section labels (landmarks and top-level headings). The default,
  and a fraction of the tokens of the full tree.
- full: the whole tree, indented, text included. For layouts the
  interactive view can't explain.

Elements get short refs (e12) that the action tools take instead of
selectors. A RefTable keeps them stable for a tab until it navigates.
"""

import itertools
import re
from dataclasses import dataclass, field

INTERACTIVE_ROLES = {
    "button", "link", "textbox", "searchbox", "combobox", "listbox", "option",
    "checkbox", "radio", "switch", "slider", "spinbutton", "tab", "menuitem",
    "menuitemcheckbox", "menuitemradio", "treeitem",
    # Chrome's own names for native controls
    "DisclosureTriangle", "PopUpButton", "ToggleButton", "Date", "DateTime",
    "InputTime", "ColorWell",
}
# Chrome-internal role names, said the way the model knows them
_ROLE_ALIASES = {
    "DisclosureTriangle": "disclosure",
    "PopUpButton": "button",
    "ToggleButton": "button",
    "Date": "date",
    "DateTime": "datetime",
    "InputTime": "time",
    "ColorWell": "color",
}
LANDMARK_ROLES = {
    "banner", "navigation", "main", "contentinfo", "complementary", "search",
    "form", "region", "dialog", "alertdialog",
}
# unnamed wrappers whose children are shown in their place
_WRAPPER_ROLES = {
    "generic", "none", "presentation", "LabelText", "paragraph", "group",
    "Section", "list", "listitem", "Canvas", "Figure",
}
# the page itself is focusable and named after its title; never an element
_DOCUMENT_ROLES = {"RootWebArea", "WebArea"}
_VALUE_ROLES = {"textbox", "searchbox", "combobox", "slider", "spinbutton"}
_SECTION_HEADING_MAX_LEVEL = 3
_NAME_MAX = 80
_VALUE_MAX = 60
_TEXT_MAX = 200
_FULL_MAX_DEPTH = 12
MAX_CHARS = 15_000


@dataclass
class Element:
    backend_id: int
    role: str
    name: str

    def label(self) -> str:
        return f'{self.role} "{self.name}"' if self.name else self.role


class RefTable:
    """Short refs for one tab's elements. The same node keeps the same ref
    across snapshots, so a ref the model read a moment ago still means what
    it did. Cleared when the tab navigates - but numbering carries on, so a
    ref from the previous page can never land on an element of the new one.
    Tabs share one counter for the same reason."""

    def __init__(self, counter: "itertools.count[int] | None" = None) -> None:
        self._by_backend: dict[int, str] = {}
        self._by_ref: dict[str, Element] = {}
        self._counter = counter if counter is not None else itertools.count(1)

    def ref_for(self, backend_id: int, role: str, name: str) -> str:
        ref = self._by_backend.get(backend_id)
        if ref is None:
            ref = f"e{next(self._counter)}"
            self._by_backend[backend_id] = ref
        self._by_ref[ref] = Element(backend_id, role, name)
        return ref

    def get(self, ref: str) -> Element | None:
        return self._by_ref.get(ref.strip().lower())

    def clear(self) -> None:
        self._by_backend.clear()
        self._by_ref.clear()


@dataclass
class Snapshot:
    text: str
    total_nodes: int
    # interactive elements found (before query/limit)
    elements: int = 0
    shown: int = 0
    unnamed: int = 0
    duplicates: int = 0
    frames: int = 0
    truncated: bool = False
    stats: dict = field(default_factory=dict)


def _clean(text: str | None, limit: int) -> str:
    # names are shown in double quotes, so inner ones become single
    text = " ".join((text or "").split()).replace('"', "'")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _props(node: dict) -> dict:
    return {p["name"]: p.get("value", {}).get("value") for p in node.get("properties", [])}


def _role(node: dict) -> str:
    return (node.get("role") or {}).get("value") or ""


def _name(node: dict, limit: int = _NAME_MAX) -> str:
    return _clean((node.get("name") or {}).get("value"), limit)


def _is_password(value: str) -> bool:
    # Chrome masks password fields itself; don't pass on even the length
    return bool(value) and set(value) <= {"•", "*", "●"}


def _value(node: dict, role: str, props: dict) -> str | None:
    if role not in _VALUE_ROLES and not props.get("editable"):
        return None
    raw = (node.get("value") or {}).get("value")
    if raw is None or raw == "":
        return None
    raw = str(raw)
    if _is_password(raw):
        return "(hidden)"
    return '"' + _clean(raw, _VALUE_MAX) + '"'


def _states(props: dict) -> list[str]:
    states = []
    if props.get("focused"):
        states.append("focused")
    checked = props.get("checked")
    if checked in ("true", True):
        states.append("checked")
    elif checked == "mixed":
        states.append("mixed")
    if props.get("pressed") in ("true", True):
        states.append("pressed")
    if props.get("selected") is True:
        states.append("selected")
    expanded = props.get("expanded")
    if expanded is True:
        states.append("expanded")
    elif expanded is False:
        states.append("collapsed")
    if props.get("disabled"):
        states.append("disabled")
    if props.get("readonly"):
        states.append("readonly")
    if props.get("required"):
        states.append("required")
    if props.get("invalid") not in (None, "false", False):
        states.append("invalid")
    return states


def _is_interactive(node: dict, role: str, name: str, props: dict) -> bool:
    if node.get("ignored") or node.get("backendDOMNodeId") is None:
        return False
    if role in _DOCUMENT_ROLES:
        return False
    if role in INTERACTIVE_ROLES:
        return True
    # custom widgets (tabindex, contenteditable) only count when named
    return bool(name) and bool(props.get("focusable") or props.get("editable"))


def _display_role(role: str, props: dict) -> str:
    if role == "generic" and props.get("editable"):
        return "textbox"
    return _ROLE_ALIASES.get(role, role)


class _Tree:
    def __init__(self, nodes: list[dict]) -> None:
        self.by_id = {n["nodeId"]: n for n in nodes}
        self.root = next(
            (n for n in nodes if not n.get("parentId")), nodes[0] if nodes else None
        )

    def children(self, node: dict) -> list[dict]:
        return [self.by_id[c] for c in node.get("childIds", []) if c in self.by_id]

    def count_options(self, node: dict) -> int:
        count, stack = 0, list(self.children(node))
        while stack:
            child = stack.pop()
            if _role(child) == "option":
                count += 1
            stack.extend(self.children(child))
        return count


def _element_line(ref: str, role: str, name: str, value: str | None, states: list[str], extra: str = "") -> str:
    parts = [ref, role]
    if name:
        parts.append(f'"{name}"')
    if value is not None and value.strip('"') != name:
        parts.append(f"value={value}")
    if extra:
        states = [*states, extra]
    if states:
        parts.append("(" + ", ".join(states) + ")")
    return " ".join(parts)


def _cap(lines: list[str], footer: list[str], max_chars: int) -> tuple[str, bool]:
    text = "\n".join(lines + footer)
    if len(text) <= max_chars:
        return text, False
    tail = [f"(cut off to stay under {max_chars} characters - pass query to narrow)", *footer]
    budget = max_chars - len("\n".join(tail)) - 1
    out, used = [], 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out + tail)[:max_chars], True


def render_interactive(
    nodes: list[dict],
    refs: RefTable,
    header: str = "",
    query: str | None = None,
    limit: int = 150,
    max_chars: int = MAX_CHARS,
) -> Snapshot:
    tree = _Tree(nodes)
    snap = Snapshot(text="", total_nodes=len(nodes))
    if tree.root is None:
        snap.text = (header + "\n" if header else "") + "(the page has no accessibility tree yet - it may still be loading)"
        return snap

    # (section label, element line fields) in document order
    found: list[tuple[str, dict]] = []
    last_key: tuple[str, str] | None = None
    heading = ""

    def walk(node: dict, landmark: str) -> None:
        nonlocal last_key, heading
        role = _role(node)
        if role == "InlineTextBox":
            return
        props = _props(node)
        ignored = node.get("ignored")
        name = "" if ignored else _name(node)

        if role == "Iframe":
            snap.frames += 1
        if not ignored and role in LANDMARK_ROLES:
            label = f'{role} "{name}"' if name else role
            saved = heading
            heading = ""
            for child in tree.children(node):
                walk(child, label)
            heading = saved
            return
        if not ignored and role == "heading":
            level = props.get("level") or 0
            if level and level <= _SECTION_HEADING_MAX_LEVEL and name:
                # a region is usually named after its own heading
                heading = "" if f'"{name}"' in landmark else _clean(name, 60)

        if _is_interactive(node, role, name, props):
            display = _display_role(role, props)
            key = (display, name)
            value = _value(node, role, props)
            if not name and role != "combobox" and value is None:
                snap.unnamed += 1
            elif key == last_key and value is None:
                snap.duplicates += 1
            else:
                extra = ""
                if role == "combobox":
                    options = tree.count_options(node)
                    if options:
                        extra = f"{options} options"
                section = " › ".join(p for p in (landmark, heading) if p)
                found.append((section, {
                    "backend_id": node["backendDOMNodeId"], "role": display, "name": name,
                    "value": value, "states": _states(props), "extra": extra,
                }))
            last_key = key
            # a select's options and a textbox's inner text are noise here
            if role in ("combobox", "textbox", "searchbox") or props.get("editable"):
                return
        for child in tree.children(node):
            walk(child, landmark)

    walk(tree.root, "")
    snap.elements = len(found)

    if query:
        needle = query.lower().strip()
        found = [
            (section, f) for section, f in found
            if needle in f["name"].lower()
            or needle in (f["value"] or "").lower()
            or needle in f["role"].lower()
            or needle in section.lower()
        ]
    matched = len(found)
    shown = found[: max(1, limit)]
    snap.shown = len(shown)

    lines = [header] if header else []
    current_section: str | None = None
    for section, f in shown:
        if section != current_section:
            if section:
                lines.append(f"## {section}")
            current_section = section
        ref = refs.ref_for(f["backend_id"], f["role"], f["name"])
        lines.append(_element_line(ref, f["role"], f["name"], f["value"], f["states"], f["extra"]))

    footer = []
    if query and not matched:
        footer.append(f'No elements match "{query}". Try another word, or snapshot without query.')
    elif matched > len(shown):
        footer.append(
            f"(showing {len(shown)} of {matched} - pass query to narrow, or scroll)"
        )
    skipped = []
    if snap.unnamed:
        skipped.append(f"{snap.unnamed} unnamed")
    if snap.duplicates:
        skipped.append(f"{snap.duplicates} repeated")
    if skipped and not query:
        footer.append("(left out: " + ", ".join(skipped) + ")")
    if snap.frames:
        footer.append(f"({snap.frames} embedded frame{'s' if snap.frames != 1 else ''} not read)")
    if not found and not query:
        footer.append("(no buttons, links or fields found - try browser_get_text to read the page)")

    snap.text, snap.truncated = _cap(lines, footer, max_chars)
    return snap


def render_full(
    nodes: list[dict],
    refs: RefTable,
    header: str = "",
    max_chars: int = MAX_CHARS,
) -> Snapshot:
    tree = _Tree(nodes)
    snap = Snapshot(text="", total_nodes=len(nodes))
    lines = [header] if header else []
    if tree.root is None:
        lines.append("(the page has no accessibility tree yet - it may still be loading)")
        snap.text = "\n".join(lines)
        return snap

    def walk(node: dict, depth: int, parent_name: str) -> None:
        role = _role(node)
        if role in ("InlineTextBox", "LineBreak"):
            return
        props = _props(node)
        if node.get("ignored"):
            for child in tree.children(node):
                walk(child, depth, parent_name)
            return
        name = _name(node, _TEXT_MAX if role == "StaticText" else _NAME_MAX)
        indent = "  " * min(depth, _FULL_MAX_DEPTH)

        if role == "StaticText":
            # list bullets and other lone symbols
            if len(name) <= 1 and not name.isalnum():
                return
            if name != parent_name:
                lines.append(f'{indent}text "{name}"')
            return
        if role in _DOCUMENT_ROLES:
            for child in tree.children(node):
                walk(child, depth, name)
            return
        if role == "Iframe":
            snap.frames += 1
            lines.append(f"{indent}iframe (contents not read)")
            return
        if role in _WRAPPER_ROLES and not name and not _is_interactive(node, role, name, props):
            for child in tree.children(node):
                walk(child, depth, parent_name)
            return

        if _is_interactive(node, role, name, props):
            snap.elements += 1
            display = _display_role(role, props)
            ref = refs.ref_for(node["backendDOMNodeId"], display, name)
            extra = ""
            if role == "combobox":
                options = tree.count_options(node)
                if options:
                    extra = f"{options} options"
            lines.append(indent + _element_line(ref, display, name, _value(node, role, props), _states(props), extra))
            if role in ("combobox", "textbox", "searchbox") or props.get("editable"):
                return
        else:
            parts = [role]
            if name:
                parts.append(f'"{name}"')
            if role == "heading" and props.get("level"):
                parts.append(f"(level {props['level']})")
            lines.append(indent + " ".join(parts))
        for child in tree.children(node):
            walk(child, depth + 1, name)

    walk(tree.root, 0, "")
    snap.shown = snap.elements
    footer = []
    if snap.frames:
        footer.append(f"({snap.frames} embedded frame{'s' if snap.frames != 1 else ''} not read)")
    snap.text, snap.truncated = _cap(lines, footer, max_chars)
    return snap


def approx_tokens(text: str) -> int:
    """Rough count for logs - about four characters a token in English."""
    return len(text) // 4


_WHITESPACE_RUNS = re.compile(r"\n\s*\n\s*\n+")


def tidy_text(text: str) -> str:
    """innerText with runs of blank lines collapsed, for browser_get_text."""
    return _WHITESPACE_RUNS.sub("\n\n", text).strip()

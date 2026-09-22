import re
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from mesh.config import settings
from mesh.logging import get_logger
from mesh.paths import ensure_dir, resource_dir

logger = get_logger(__name__)

# Ships with the app, so it is a bundled resource, not user state.
BUILTIN_DIR = resource_dir() / "skills"
_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


@dataclass
class Skill:
    name: str
    description: str
    body: str
    source: str  # builtin | user
    path: str


def _parse(path: Path, source: str) -> Skill | None:
    text = path.read_text(encoding="utf-8")
    m = _FRONTMATTER.match(text)
    meta = {}
    body = text
    if m:
        try:
            meta = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError as exc:
            logger.warning("skill_frontmatter_invalid", path=str(path), error=str(exc))
        body = text[m.end():]
    name = str(meta.get("name") or path.stem)
    description = str(meta.get("description") or "").strip()
    if not description:
        logger.warning("skill_missing_description", path=str(path))
        return None
    return Skill(name=name, description=description, body=body.strip(), source=source, path=str(path))


def user_dir() -> Path:
    d = settings.skills_dir
    ensure_dir(d)
    return d


def load() -> dict[str, Skill]:
    found: dict[str, Skill] = {}
    for d, source in ((BUILTIN_DIR, "builtin"), (user_dir(), "user")):
        if not d.is_dir():
            continue
        for path in sorted(d.glob("*.md")):
            skill = _parse(path, source)
            if skill is not None:
                found[skill.name] = skill
    return found


def prompt_section() -> str:
    skills = load()
    if not skills:
        return ""
    lines = [f"- {s.name}: {s.description}" for s in skills.values()]
    return (
        " Skills: instructions for specific kinds of work, loaded on demand. When a request "
        "matches one, call use_skill with its name before doing anything else and follow it. "
        "Available:" + chr(10) + chr(10).join(lines)
    )


def use(name: str) -> str:
    skills = load()
    skill = skills.get(name)
    if skill is None:
        return f"No skill called '{name}'. Available: {', '.join(sorted(skills)) or 'none'}."
    return f"# Skill: {skill.name}" + chr(10) * 2 + skill.body


def listing() -> list[dict]:
    return [asdict(s) for s in load().values()]


def raw(name: str) -> str | None:
    skill = load().get(name)
    return Path(skill.path).read_text(encoding="utf-8") if skill else None


def save_user(name: str, content: str) -> dict:
    """write a user skill; the file's frontmatter must carry a description"""
    if not _NAME.match(name):
        raise ValueError("name: lowercase letters, digits and dashes only")
    if not _FRONTMATTER.match(content) or not (yaml.safe_load(_FRONTMATTER.match(content).group(1)) or {}).get("description"):
        raise ValueError("the file needs frontmatter with a description, like: ---\\ndescription: ...\\n---")
    existing = load().get(name)
    if existing is not None and existing.source == "builtin":
        raise ValueError("that name belongs to a built-in skill")
    path = user_dir() / f"{name}.md"
    path.write_text(content, encoding="utf-8")
    skill = _parse(path, "user")
    logger.info("skill_saved", name=name)
    return asdict(skill)


def delete_user(name: str) -> None:
    skill = load().get(name)
    if skill is None:
        return
    if skill.source != "user":
        raise ValueError("built-in skills can't be deleted")
    Path(skill.path).unlink(missing_ok=True)
    logger.info("skill_deleted", name=name)


TOOL = {
    "name": "use_skill",
    "description": "Load the full instructions for a skill by name. Do this before starting work that a skill covers.",
    "input_schema": {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
    },
}

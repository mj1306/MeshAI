import asyncio
import json

from mesh.core import skills
from mesh.hud_server import broadcast
from mesh.logging import get_logger
from mesh.storage import review

logger = get_logger(__name__)

PROMPT = (
    " Anything you would send or produce on the user's behalf goes through the review queue: "
    "propose_email for any email (never draft or send one directly), save_artifact for any "
    "document you write for them (kind document waits for their approval in Artifacts, kind "
    "note is kept immediately and is yours to extend). They approve, edit or discard each "
    "item in the console and can ask you to revise one. Work in the batch size they ask for "
    "and stop."
)

TOOLS = [
    {
        "name": "propose_email",
        "description": (
            "Queue an email for the user to review. Nothing is drafted or sent until they "
            "approve it in the Review page. Plain text body, ready to send as-is."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "recipient email address"},
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "plain text, no markdown"},
                "note": {"type": "string", "description": "one line of context for the user"},
                "attachments": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "ids of approved artifacts to attach",
                },
                "supersedes": {
                    "type": "string",
                    "description": "id of the proposal this revises, when the user asked for changes",
                },
            },
            "required": ["to", "subject", "body"],
        },
    },
    {
        "name": "save_artifact",
        "description": (
            "Save something you wrote. kind 'document': goes to the Artifacts page for the user's "
            "approval before it can be attached or used (set parent when it's derived from another "
            "artifact so they see the changes). kind 'note': kept immediately, for your own working "
            "notes the user can read and edit. LaTeX documents are compiled to PDF automatically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["document", "note"]},
                "title": {"type": "string"},
                "filename": {"type": "string", "description": "e.g. report.tex or notes.md"},
                "content": {"type": "string"},
                "note": {"type": "string", "description": "what this is or what changed, for the user"},
                "parent": {"type": "string", "description": "artifact id this was derived from"},
            },
            "required": ["kind", "title", "filename", "content"],
        },
    },
    {
        "name": "list_artifacts",
        "description": "List saved artifacts with ids, kinds, titles and status.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_artifact",
        "description": "Read an artifact's full content by id.",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    },
    {
        "name": "update_artifact",
        "description": (
            "Replace the content of a note. Documents can't be edited in place - save a new one "
            "with parent set."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "content": {"type": "string"}},
            "required": ["id", "content"],
        },
    },
    skills.TOOL,
]

TOOL_NAMES = {t["name"] for t in TOOLS}


async def compile_later(artifact_id: str) -> None:
    art = await asyncio.to_thread(review.get_artifact, artifact_id)
    if art is None:
        return
    _, err = await asyncio.to_thread(review.ensure_pdf, art)
    if err:
        logger.warning("artifact_pdf_failed", artifact_id=artifact_id, error=err)
    await notify()


async def notify() -> None:
    counts = await asyncio.to_thread(review.counts)
    await broadcast({"type": "review_changed", "counts": counts})


async def call(name: str, args: dict, session_id: str | None) -> str | None:
    if name not in TOOL_NAMES:
        return None
    try:
        if name == skills.TOOL["name"]:
            return skills.use(args["name"])
        if name == "propose_email":
            attachments = [a for a in (args.get("attachments") or []) if isinstance(a, str)]
            for aid in attachments:
                art = await asyncio.to_thread(review.get_artifact, aid)
                if art is None:
                    return f"No artifact with id {aid}."
                if art["status"] != "approved":
                    return f"Artifact '{art['title']}' isn't approved yet; the user has to approve it in Artifacts first."
            p = await asyncio.to_thread(
                review.add_proposal, session_id, args["to"], args["subject"], args["body"],
                args.get("note", ""), attachments, args.get("supersedes"),
            )
            await notify()
            return (
                f"Queued as proposal #{p['seq']} (id {p['id']}) for the user's review. "
                "Don't draft it yourself; they'll approve, edit or discard it in the Review page."
            )
        if name == "save_artifact":
            a = await asyncio.to_thread(
                review.add_artifact, session_id, args["kind"], args["title"], args["filename"],
                args["content"], args.get("note", ""), args.get("parent"),
            )
            await notify()
            if review.is_tex(a):
                asyncio.create_task(compile_later(a["id"]))
            status = "saved" if a["status"] == "approved" else "waiting for the user's approval in Artifacts"
            return f"Artifact '{a['title']}' {status} (id {a['id']})."
        if name == "list_artifacts":
            items = await asyncio.to_thread(review.list_artifacts)
            if not items:
                return "No artifacts yet."
            return json.dumps(
                [{k: a[k] for k in ("id", "kind", "status", "title", "filename", "parent_id", "updated_at")} for a in items],
                indent=1,
            )
        if name == "read_artifact":
            a = await asyncio.to_thread(review.get_artifact, args["id"])
            if a is None:
                return "No such artifact."
            return f"# {a['title']} ({a['kind']}, {a['status']})" + chr(10) * 2 + a["content"]
        if name == "update_artifact":
            a = await asyncio.to_thread(review.get_artifact, args["id"])
            if a is None:
                return "No such artifact."
            if a["kind"] != "note":
                return "Only notes can be updated in place."
            await asyncio.to_thread(review.update_artifact, args["id"], {"content": args["content"]})
            await notify()
            return f"Updated '{a['title']}'."
    except KeyError as exc:
        return f"Missing argument: {exc}"
    return None

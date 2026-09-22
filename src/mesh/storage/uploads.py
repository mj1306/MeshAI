import mimetypes
import re
import uuid
from pathlib import Path

from mesh.config import settings
from mesh.paths import ensure_dir

MAX_BYTES = 20 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".toml", ".xml", ".html", ".css",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".rs", ".c", ".h", ".cpp", ".java", ".go",
    ".sh", ".ps1", ".sql", ".tex", ".log", ".ini", ".cfg", ".env.example",
}


def _dir() -> Path:
    d = settings.uploads_dir
    ensure_dir(d)
    return d


def _safe_name(name: str) -> str:
    name = Path(name).name or "file"
    return re.sub(r"[^A-Za-z0-9._ -]+", "_", name)[:120]


def guess_mime(name: str, declared: str | None) -> str:
    if declared and declared != "application/octet-stream":
        return declared.split(";")[0].strip()
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def kind_of(name: str, mime: str) -> str | None:
    if mime in IMAGE_TYPES:
        return "image"
    if mime == "application/pdf":
        return "pdf"
    if mime.startswith("text/") or Path(name).suffix.lower() in TEXT_EXTENSIONS:
        return "text"
    return None


def save(name: str, mime: str, data: bytes) -> dict:
    name = _safe_name(name)
    kind = kind_of(name, mime)
    if kind is None:
        raise ValueError(f"{name}: only images, PDFs and text files can be attached")
    if len(data) > MAX_BYTES:
        raise ValueError(f"{name}: over the {MAX_BYTES // (1024 * 1024)} MB limit")
    if kind == "image" and len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"{name}: images have to be under 5 MB")
    upload_id = uuid.uuid4().hex
    (_dir() / f"{upload_id}__{name}").write_bytes(data)
    return {"id": upload_id, "name": name, "mime": mime, "size": len(data), "kind": kind}


def wipe() -> None:
    for f in _dir().iterdir():
        f.unlink(missing_ok=True)


def get(upload_id: str) -> dict | None:
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
        return None
    for path in _dir().glob(f"{upload_id}__*"):
        name = path.name.split("__", 1)[1]
        mime = guess_mime(name, None)
        return {
            "id": upload_id,
            "name": name,
            "mime": mime,
            "size": path.stat().st_size,
            "kind": kind_of(name, mime),
            "path": str(path),
        }
    return None

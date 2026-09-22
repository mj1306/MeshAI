import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from mesh.logging import get_logger
from mesh.paths import ensure_dir, resource_dir

logger = get_logger(__name__)

# A bundled binary when present, hence resource_dir(); tectonic_path()
# still falls back to whatever is on PATH.
_TOOLS_DIR = resource_dir() / "tools" / "tectonic"

_PDFTEX_ONLY = re.compile(r"^\s*(\\input\{glyphtounicode\}|\\pdfgentounicode\s*=\s*1)\s*$", re.MULTILINE)


def tectonic_path() -> Path | None:
    local = _TOOLS_DIR / ("tectonic.exe" if (_TOOLS_DIR / "tectonic.exe").exists() else "tectonic")
    if local.exists():
        return local
    found = shutil.which("tectonic")
    return Path(found) if found else None


def available() -> bool:
    return tectonic_path() is not None


def compile_tex(source: str, out_pdf: Path, timeout_s: int = 180) -> str | None:
    engine = tectonic_path()
    if engine is None:
        return "tectonic isn't installed (expected tools/tectonic/tectonic.exe)"
    cleaned = _PDFTEX_ONLY.sub("%", source)
    with tempfile.TemporaryDirectory() as tmp:
        tex = Path(tmp) / "resume.tex"
        tex.write_text(cleaned, encoding="utf-8")
        try:
            proc = subprocess.run(
                [str(engine), "--outdir", tmp, "--chatter", "minimal", str(tex)],
                capture_output=True, text=True, timeout=timeout_s, cwd=tmp,
            )
        except subprocess.TimeoutExpired:
            return "compile timed out"
        pdf = Path(tmp) / "resume.pdf"
        if proc.returncode != 0 or not pdf.exists():
            tail = (proc.stdout + proc.stderr).strip().splitlines()
            detail = " | ".join(line.strip() for line in tail if line.strip().startswith(("!", "l.", "error")))[:600]
            logger.warning("tex_compile_failed", detail=detail or (proc.stdout + proc.stderr)[-600:])
            return detail or "compile failed"
        ensure_dir(out_pdf.parent)
        shutil.copyfile(pdf, out_pdf)
    return None

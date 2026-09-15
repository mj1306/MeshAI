import re
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from pypdf import PdfReader

from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("documents")
logger = get_logger(__name__)

mcp = MCPServer("documents")

# Read-only, and only under the user's own home folder - system
# directories have nothing worth reading aloud and shouldn't be reachable
# from a path the model made up.
HOME = Path.home().resolve()

# One call returns at most this much: enough for a full lecture deck or
# problem set, but a cap so a 200-page textbook can't flood the
# conversation. Everything returned stays in the conversation history and
# gets re-sent on every later turn, so bigger isn't free.
DEFAULT_MAX_PAGES = 40
MAX_CHARS = 50_000

_READ_PDF_DESCRIPTION = (
    "Read the text of a PDF on the user's machine - lecture slides, a "
    "problem set, a paper - so you can answer questions about it. The "
    "text comes back page by page with page markers, so cite pages when "
    "that helps. If you only know the file's name and not its full path, "
    "find it first with the filesystem search_files tool. Long documents "
    "are returned in chunks: the response says which pages it covered and "
    "how to get the rest, so ask for more pages if the answer isn't in "
    "what you have. Scanned PDFs (photos of pages) have no extractable "
    "text and come back marked as such - say so rather than guessing."
)


def _resolve_pdf(path: str) -> tuple[Path | None, str | None]:
    """Returns (resolved path, error). Refuses anything outside home, and
    anything that isn't a .pdf, before touching the file."""
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return None, f"Couldn't understand the path '{path}'."
    if not target.is_relative_to(HOME):
        return None, "That file is outside your home folder, which is all I can read."
    if not target.is_file():
        return None, f"No file found at '{path}'."
    if target.suffix.lower() != ".pdf":
        return None, "That isn't a PDF. For plain text or markdown files use read_text_file instead."
    return target, None


def _page_text(reader: PdfReader, index: int) -> str:
    try:
        text = reader.pages[index].extract_text() or ""
    except Exception as exc:  # noqa: BLE001 - pypdf raises a wide range on odd PDFs
        logger.warning("pdf_page_extract_failed", page=index + 1, error=str(exc))
        return ""
    # Collapse the runs of spaces PDF extraction produces without touching
    # line breaks, which usually carry real structure (bullets, equations).
    return re.sub(r"[ \t]+", " ", text).strip()


@mcp.tool(description=_READ_PDF_DESCRIPTION)
def read_pdf(path: str, start_page: int = 1, end_page: int | None = None) -> str:
    """
    Read a PDF's text, page by page.

    Args:
        - path (str): full path to the PDF (use search_files to find it).
        - start_page (int): first page to read, 1-based. Defaults to 1.
        - end_page (int | None): last page to read, inclusive. Defaults to
          up to 40 pages from start_page.

    Returns:
        - The document's text with page markers, plus a header saying
          which pages were covered and how to continue - or an error
          message.
    """
    target, error = _resolve_pdf(path)
    if error:
        return error

    try:
        reader = PdfReader(str(target))
        if reader.is_encrypted:
            reader.decrypt("")  # many "encrypted" PDFs just have an empty owner password
        total = len(reader.pages)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pdf_open_failed", path=str(target), error=str(exc))
        return "Couldn't open that PDF - it may be corrupted or password protected."

    if total == 0:
        return f"'{target.name}' has no pages."
    start = max(1, start_page)
    if start > total:
        return f"'{target.name}' only has {total} page{'s' if total != 1 else ''}."
    end = min(total, end_page if end_page else start + DEFAULT_MAX_PAGES - 1)
    if end < start:
        return "end_page has to be at or after start_page."

    blocks: list[str] = []
    chars = 0
    last_page = start - 1
    any_text = False
    for page_number in range(start, end + 1):
        text = _page_text(reader, page_number - 1)
        if text:
            any_text = True
        block = f"--- Page {page_number} of {total} ---\n{text or '(no extractable text on this page)'}"
        if blocks and chars + len(block) > MAX_CHARS:
            break
        blocks.append(block)
        chars += len(block)
        last_page = page_number

    header = f"{target.name}: {total} pages. Showing pages {start}-{last_page}."
    if last_page < total:
        header += f" To continue, call read_pdf again with start_page={last_page + 1}."
    if not any_text:
        header += (
            " None of these pages contain extractable text - this looks like a "
            "scanned PDF (images of pages), which can't be read this way."
        )

    logger.info("pdf_read", file=target.name, pages=f"{start}-{last_page}", total=total, chars=chars)
    return header + "\n\n" + "\n\n".join(blocks)


if __name__ == "__main__":
    mcp.run(transport="stdio")

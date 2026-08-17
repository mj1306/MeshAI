import re

_ABBREVIATIONS = {
    "dr", "mr", "mrs", "ms", "prof", "sr", "jr", "st",
    "vs", "etc", "eg", "ie", "us", "uk", "no", "approx",
}

_BOUNDARY_RE = re.compile(r'[.!?]+\s')


def _ends_with_abbreviation(candidate: str) -> bool:
    words = candidate.strip().split()
    if not words:
        return False
    last_word = re.sub(r"[^a-zA-Z]", "", words[-1]).lower()
    return last_word in _ABBREVIATIONS


class SentenceChunker:
    def __init__(self) -> None:
        self._buffer = ""

    def feed(self, delta: str) -> list[str]:
        self._buffer += delta
        sentences: list[str] = []
        pos = 0
        for match in _BOUNDARY_RE.finditer(self._buffer): 
            end = match.end()
            candidate = self._buffer[pos:end]
            if _ends_with_abbreviation(candidate):
                continue
            stripped = candidate.strip()
            if stripped:
                sentences.append(stripped)
            pos = end
        self._buffer = self._buffer[pos:]
        return sentences

    def flush(self) -> str | None:
        remainder = self._buffer.strip()
        self._buffer = ""
        return remainder or None

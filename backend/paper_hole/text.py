"""Text handling shared by indexing and searching."""

import re
import unicodedata

MIN_WORD = 3
WORD = re.compile(r"[^\W_]+")
_EDGES = re.compile(r"^[\W_]+|[\W_]+$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HYPHEN_BREAK = re.compile(r"(?<=[^\W\d_])[-\u2010]\n[ \t]*(?=([^\W\d_]))")


def fold(text: str) -> str:
    """Lower-case and drop accents, so that 'Müller' equals 'muller'."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def clean(page: str) -> str:
    """Join words hyphenated at a line end and fold the page for the index."""
    page = _CONTROL.sub(" ", page)
    page = re.sub("\u00ad\n?[ \t]*", "", page)
    # Only a lower-case continuation is one word; "E-Mail-\nAdresse" keeps its hyphen.
    page = _HYPHEN_BREAK.sub(lambda m: "" if m.group(1).islower() else "-", page)
    return fold(page)


def parse_query(query: str) -> tuple[list[str], list[str], list[str], str]:
    """Split a query into (tag tokens, searched words, ignored short words, text query)."""
    tags: list[str] = []
    words: list[str] = []
    ignored: list[str] = []
    text_tokens: list[str] = []
    for token in _CONTROL.sub(" ", query).split():
        if token.startswith("/"):
            if len(token) > 1:
                tags.append(token[1:])
            continue
        text_tokens.append(token)
        word = _EDGES.sub("", fold(token))
        if len(word) < MIN_WORD:
            ignored.append(token)
        elif word not in words:
            words.append(word)
    return tags, words, ignored, " ".join(text_tokens)


def query_words(query: str) -> tuple[list[str], list[str]]:
    """Split a query into (searched words, ignored words that are too short)."""
    words: list[str] = []
    ignored: list[str] = []
    for token in _CONTROL.sub(" ", query).split():
        word = _EDGES.sub("", fold(token))
        if len(word) < MIN_WORD:
            ignored.append(token)
        elif word not in words:
            words.append(word)
    return words, ignored


def fts_quote(word: str) -> str:
    """One FTS5 string literal: operators and quotes in it are plain text."""
    return '"' + word.replace('"', '""') + '"'


def has_whole_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])", text) is not None

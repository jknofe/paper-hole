"""Search: every word must occur in a document, exactly or with typos."""

import sqlite3
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .fuzzy import candidate_pieces, pattern_masks, percentage, typo_limit, typos_in
from .tags import document_tags_map, resolve_tag
from .text import fts_quote, has_whole_word, parse_query


@dataclass
class WordMatch:
    """How one search word occurs in one document."""

    score: int
    pages: set[int] = field(default_factory=set)
    terms: set[str] = field(default_factory=set)


def _exact(db: sqlite3.Connection, word: str) -> dict[int, WordMatch]:
    matches: dict[int, WordMatch] = {}
    rows = db.execute(
        "SELECT doc_id, page, text FROM pages WHERE pages MATCH ?",
        (fts_quote(word),),
    )
    for row in rows:
        match = matches.setdefault(row["doc_id"], WordMatch(95, terms={word}))
        match.pages.add(row["page"])
        if match.score < 100 and has_whole_word(row["text"], word):
            match.score = 100
    return matches


def similar_terms(db: sqlite3.Connection, word: str) -> dict[str, int]:
    """Indexed words that contain the word with 1 to limit typos."""
    limit = typo_limit(word)
    if not limit:
        return {}
    pieces = sorted(candidate_pieces(word, limit))
    condition = " OR ".join("instr(word, ?)" for _ in pieces)
    rows = db.execute(
        f"SELECT word FROM words WHERE length(word) >= ? AND ({condition})",
        (len(word) - limit, *pieces),
    )
    masks = pattern_masks(word)
    terms = {}
    for (term,) in rows:
        typos = typos_in(masks, len(word), term)
        if 0 < typos <= limit:
            terms[term] = typos
    return terms


def _similar(db: sqlite3.Connection, word: str, skip: set[int]) -> dict[int, WordMatch]:
    """Matches with typos in the documents that lack the word as typed."""
    terms = similar_terms(db, word)
    names = list(terms)
    matches: dict[int, WordMatch] = {}
    for start in range(0, len(names), 500):
        chunk = names[start : start + 500]
        rows = db.execute(
            "SELECT word, doc_id, page FROM words JOIN postings ON word_id = words.id "
            f"WHERE word IN ({','.join('?' * len(chunk))})",
            chunk,
        )
        for term, doc_id, page in rows:
            if doc_id in skip:
                continue
            score = percentage(terms[term], len(word))
            match = matches.get(doc_id)
            if match is None or score > match.score:
                match = matches[doc_id] = WordMatch(score)
            if score == match.score:
                match.pages.add(page)
                match.terms.add(term)
    return matches


def _highlights(terms: set[str]) -> list[str]:
    # Folding turns "ß" into "ss"; the viewer needs the written form too.
    return sorted(terms | {term.replace("ss", "ß") for term in terms if "ss" in term})


def _result(
    row: sqlite3.Row,
    match: int | None,
    similar: bool,
    page: int,
    highlight: list[str],
    tags: list[str],
) -> dict:
    return {
        "id": row["id"],
        "name": PurePosixPath(row["path"]).name,
        "modified": row["mtime_ns"] // 1_000_000,
        "version": f"{row['mtime_ns']}-{row['size']}",
        "state": row["state"],
        "match": match,
        "similar": similar,
        "page": page,
        "highlight": highlight,
        "tags": tags,
    }


def active_documents(db: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    """Every document once: of files with the same bytes, the oldest, shortest path."""
    unique: dict[str, sqlite3.Row] = {}
    for row in db.execute("SELECT * FROM documents ORDER BY mtime_ns, length(path), path"):
        unique.setdefault(row["hash"] or row["path"], row)
    return {row["id"]: row for row in unique.values()}


def search(db: sqlite3.Connection, query: str) -> dict:
    tag_tokens, words, ignored, text_query = parse_query(query)
    filter_tags: list[str] = []
    for token in tag_tokens:
        resolved = resolve_tag(db, token)
        if resolved is None:
            return {"results": [], "ignored": ignored, "similar": [], "tags": []}
        if resolved not in filter_tags:
            filter_tags.append(resolved)

    documents = active_documents(db)
    tags_by_doc = document_tags_map(db, set(documents))
    if filter_tags:
        required = set(filter_tags)
        documents = {
            doc_id: row
            for doc_id, row in documents.items()
            if required.issubset(tags_by_doc.get(doc_id, ()))
        }

    if not words:
        newest = sorted(documents.values(), key=lambda row: (-row["mtime_ns"], row["path"]))
        results = [
            _result(row, None, False, 1, [], tags_by_doc.get(row["id"], [])) for row in newest
        ]
        return {"results": results, "ignored": ignored, "similar": [], "tags": filter_tags}

    # Ignored words were not looked for, so their share of the typed characters is
    # missing from every match. /<tag> filter tokens do not count as typed words.
    # Rounded down: only a complete match shows 100.
    typed = len(text_query)
    searched = typed - sum(map(len, ignored))

    per_word = []
    for word in words:
        matches = _exact(db, word)
        matches.update(_similar(db, word, set(matches)))
        per_word.append(matches)

    found = set(documents).intersection(*per_word)
    ranked = []
    similar: dict[str, int] = {}
    for doc_id in found:
        row = documents[doc_id]
        hits = [matches[doc_id] for matches in per_word]
        score = min(hit.score for hit in hits)
        pages = sorted(set().union(*(hit.pages for hit in hits)))
        # max() keeps the first of equals, which is the earliest page.
        best = max(pages, key=lambda page: sum(page in hit.pages for hit in hits))
        terms = set().union(*(hit.terms for hit in hits))
        # Newest first; matches with typos follow the exact ones.
        order = (score < 95, -row["mtime_ns"], row["path"])
        match = score * searched // typed
        ranked.append(
            (
                order,
                _result(
                    row,
                    match,
                    score < 95,
                    best,
                    _highlights(terms),
                    tags_by_doc.get(row["id"], []),
                ),
            )
        )
        for hit in hits:
            if hit.score < 95:
                for term in hit.terms:
                    similar[term] = max(hit.score, similar.get(term, 0))
    return {
        "results": [result for _, result in sorted(ranked, key=lambda item: item[0])],
        "ignored": ignored,
        "similar": sorted(similar, key=lambda term: (-similar[term], term)),
        "tags": filter_tags,
    }

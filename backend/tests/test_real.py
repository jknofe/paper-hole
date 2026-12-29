"""Checks over the user's real PDFs, mounted read-only at PDF_ROOT.

The documents are private: words and file names are never printed, only
document ids and counts.
"""

import hashlib
import os
import random
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from paper_hole.api import create_app
from paper_hole.fuzzy import typo_limit
from paper_hole.index import connect
from paper_hole.text import WORD

ROOT = Path(os.environ.get("PDF_ROOT", "/pdfs"))

pytestmark = pytest.mark.skipif(
    not ROOT.is_dir() or not any(ROOT.rglob("*.[pP][dD][fF]")),
    reason="no real PDFs mounted at PDF_ROOT",
)


def snapshot():
    return {
        path.relative_to(ROOT): (path.stat().st_size, hashlib.sha256(path.read_bytes()).digest())
        for path in ROOT.rglob("*")
        if path.is_file()
    }


@pytest.fixture(scope="module")
def scanned(tmp_path_factory):
    before = snapshot()
    with TestClient(create_app(ROOT, tmp_path_factory.mktemp("data"))) as client:
        scanner = client.app.state.scanner
        scanner.wait()
        with connect(scanner.database) as db:
            words = {}
            for row in db.execute("SELECT doc_id, text FROM pages ORDER BY rowid"):
                words.setdefault(row["doc_id"], set()).update(WORD.findall(row["text"]))
        yield client, before, words


def results(client, query=""):
    return client.get("/api/documents", params={"q": query}).json()["results"]


def fail_for(label, ids, checked):
    print(f"{label}: {checked} checked, {len(ids)} failed")
    if ids:
        pytest.fail(f"{label}: failed for document ids {ids}", pytrace=False)


def sample(words, minimum):
    pool = sorted(word for word in words if word.isalpha() and len(word) >= minimum)
    return random.Random(len(pool)).sample(pool, min(5, len(pool)))


def test_every_pdf_is_listed_once_with_a_state(scanned):
    client, before, _ = scanned
    command = ["find", str(ROOT), "-type", "f", "-iname", "*.pdf", "-print0"]
    found = subprocess.run(command, capture_output=True, check=True).stdout.split(b"\0")[:-1]
    expected = len({before[Path(os.fsdecode(path)).relative_to(ROOT)] for path in found})
    listed = results(client)
    states = [hit["state"] for hit in listed]
    counts = {state: states.count(state) for state in states}
    print(f"find: {len(found)}, unique: {expected}, listed: {len(listed)}, states: {counts}")
    assert len(listed) == expected
    assert set(states) <= {"ok", "no text", "error"}


def test_sampled_words_and_their_inner_parts_are_found(scanned):
    client, _, words = scanned
    ok = [hit["id"] for hit in results(client) if hit["state"] == "ok"]
    failed, checked = [], 0
    for doc_id in ok:
        for word in sample(words[doc_id], 5):
            queries = [word, word[1:-1], word[1:4]]
            checked += len(queries)
            if any(doc_id not in {r["id"] for r in results(client, q)} for q in queries):
                failed.append(doc_id)
    assert checked
    fail_for("exact and inner part", sorted(set(failed)), checked)


def typos_of(word, rng):
    """One word per kind of typo, with as many typos as the word allows."""

    def apply(word, kind, at):
        letter = rng.choice([c for c in "abcdefghijklmnopqrstuvwxyz" if c != word[at]])
        return {
            "swap": word[:at] + word[at + 1] + word[at] + word[at + 2 :],
            "replace": word[:at] + letter + word[at + 1 :],
            "drop": word[:at] + word[at + 1 :],
            "add": word[:at] + letter + word[at:],
        }[kind]

    for kind in ("swap", "replace", "drop", "add"):
        typed = word
        for part in range(typo_limit(word)):
            half = len(typed) // 2
            at = rng.randrange(part * half, part * half + half - 1)
            typed = apply(typed, kind, at)
        # A dropped letter may take the word below the length that allows the typos.
        if typed != word and typo_limit(typed) >= typo_limit(word):
            yield typed


def test_sampled_words_with_typos_are_found(scanned):
    client, _, words = scanned
    ok = [hit["id"] for hit in results(client) if hit["state"] == "ok"]
    rng = random.Random(7)
    failed, checked = [], 0
    for doc_id in ok:
        for word in sample(words[doc_id], 5):
            for typed in typos_of(word, rng):
                checked += 1
                if doc_id not in {r["id"] for r in results(client, typed)}:
                    failed.append(doc_id)
    assert checked
    fail_for("typos", sorted(set(failed)), checked)


def test_downloads_are_the_unchanged_originals(scanned):
    client, before, _ = scanned
    hashes = {}
    for path, (_, digest) in before.items():
        hashes.setdefault(path.name, set()).add(digest)
    failed = []
    listed = results(client)
    for hit in listed:
        response = client.get(f"/api/documents/{hit['id']}/file", params={"download": 1})
        if hashlib.sha256(response.content).digest() not in hashes[hit["name"]]:
            failed.append(hit["id"])
    fail_for("download hash", failed, len(listed))


def test_scan_leaves_the_folder_unchanged(scanned):
    before = scanned[1]
    after = snapshot()
    changed = sum(before.get(path) != after.get(path) for path in before.keys() | after.keys())
    print(f"files: {len(before)} before, {len(after)} after, {changed} differ")
    assert not changed

import pytest

from paper_hole.index import connect, create, remove, store
from paper_hole.search import search


@pytest.fixture
def db(tmp_path):
    create(tmp_path / "index.sqlite")
    with connect(tmp_path / "index.sqlite") as connection:
        yield connection


def add(db, path, *pages, mtime=1):
    return store(db, path, 1, mtime, list(pages))


def found(db, query):
    return [(hit["name"], hit["match"]) for hit in search(db, query)["results"]]


def test_percentage_rules(db):
    add(db, "a.pdf", "Müller Stromrechnung")
    assert found(db, "stromrechnung") == [("a.pdf", 100)]
    assert found(db, "STROMRECHNUNG muller") == [("a.pdf", 100)]
    assert found(db, "rechnung") == [("a.pdf", 95)]
    assert found(db, "stormrechnong") == [("a.pdf", 85)]
    # The weakest word counts.
    assert found(db, "muller rechnung") == [("a.pdf", 95)]
    assert found(db, "muller stormrechnong") == [("a.pdf", 85)]


def test_ignored_words_lower_the_percentage_by_their_characters(db):
    add(db, "a.pdf", "some text")
    assert found(db, "no text") == [("a.pdf", 71)]  # 5 of 7 characters
    assert found(db, "  no   text ") == [("a.pdf", 71)]
    assert found(db, "a " + "text " * 39) == [("a.pdf", 99)]  # never rounded up to 100
    # Still an exact match, not a similar one.
    assert [hit["similar"] for hit in search(db, "no text")["results"]] == [False]
    assert [hit["similar"] for hit in search(db, "no texxt")["results"]] == [True]


def test_stormrechnong_finds_stromrechnung(db):
    add(db, "a.pdf", "Ihre Stromrechnung")
    result = search(db, "stormrechnong")
    assert result["similar"] == ["stromrechnung"]
    assert result["results"][0]["highlight"] == ["stromrechnung"]


def test_all_words_must_occur_on_any_page(db):
    add(db, "both.pdf", "alpha", "omega")
    add(db, "one.pdf", "alpha")
    assert found(db, "alpha omega") == [("both.pdf", 100)]
    assert found(db, "alpha missing") == []


def test_short_words_and_digits_match_exactly_only(db):
    add(db, "a.pdf", "haus 2024123")
    assert found(db, "maus") == []
    assert found(db, "2024124") == []
    assert found(db, "202") == [("a.pdf", 95)]


def test_exact_before_similar_then_relevance(db):
    add(db, "similar.pdf", "vertrog")
    add(db, "inside.pdf", "mietvertrag")
    add(db, "whole.pdf", "vertrag")
    assert found(db, "vertrag") == [("whole.pdf", 100), ("inside.pdf", 95), ("similar.pdf", 86)]


def test_same_percentage_sorts_by_relevance(db):
    add(db, "often.pdf", "vertrag vertrag vertrag vertrag", mtime=1)
    add(db, "once.pdf", "vertrag and a long run of other words around it", mtime=2)
    for number in range(3):
        add(db, f"other{number}.pdf", "unrelated")
    assert found(db, "vertrag") == [("often.pdf", 100), ("once.pdf", 100)]


def test_best_page_has_most_words_then_comes_first(db):
    add(db, "a.pdf", "alpha", "omega alpha", "alpha omega")
    assert search(db, "alpha omega")["results"][0]["page"] == 2


def test_empty_query_lists_everything_newest_first(db):
    add(db, "old.pdf", "text", mtime=1)
    add(db, "new.pdf", "", mtime=2)
    store(db, "broken.pdf", 1, 0, None)
    result = search(db, "ab")
    assert [(r["name"], r["state"], r["match"]) for r in result["results"]] == [
        ("new.pdf", "no text", None),
        ("old.pdf", "ok", None),
        ("broken.pdf", "error", None),
    ]
    assert result["ignored"] == ["ab"]


def test_hostile_query_is_harmless(db):
    add(db, "a.pdf", "alpha")
    for query in ['"', "alpha OR beta", "NEAR(", "*:^-", "a\x00bc"]:
        search(db, query)


def test_replaced_and_removed_text_is_gone(db):
    doc = add(db, "a.pdf", "alpha")
    assert add(db, "a.pdf", "omega") == doc
    assert found(db, "alpha") == []
    remove(db, doc)
    assert found(db, "omega") == []

"""Tests for deterministic rule-based auto-tagging and /<tag> search."""

import pytest
from fastapi.testclient import TestClient

from paper_hole import index
from paper_hole.api import create_app
from paper_hole.index import connect, create, store
from paper_hole.search import search
from paper_hole.tags import classify, list_tags


@pytest.fixture
def db(tmp_path):
    create(tmp_path / "index.sqlite")
    with connect(tmp_path / "index.sqlite") as connection:
        yield connection


@pytest.fixture
def read(monkeypatch):
    def extract(pdf):
        return [pdf.read_text(encoding="utf-8")]

    monkeypatch.setattr(index, "extract_pages", extract)
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"x"))


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        ("doc.pdf", "Rechnungsnummer 42 Gesamtbetrag 99 EUR", "rechnung"),
        ("doc.pdf", "Letzte Mahnung wegen offenem Betrag", "mahnung"),
        ("doc.pdf", "Versicherungsschein Police Nr 123", "versicherung"),
        ("doc.pdf", "AOK Krankenkasse Versichertennummer 1", "krankenkasse"),
        ("doc.pdf", "Aktenzeichen 123 Rechtsbehelfsbelehrung", "behorde"),
        ("doc.pdf", "Steuerbescheid Einkommensteuer 2025", "steuer"),
        ("doc.pdf", "Kontoauszug ING-DiBa Girokonto Saldo", "bank"),
        ("doc.pdf", "Vertragsnummer 88 Kündigungsfrist 3 Monate", "vertrag"),
        ("doc.pdf", "Entgeltabrechnung Lohnabrechnung Steuerklasse", "gehalt"),
        ("doc.pdf", "Arztbrief Befundbericht Praxis", "arzt"),
        ("doc.pdf", "Mietvertrag Nebenkostenabrechnung Kaltmiete", "wohnen"),
        ("doc.pdf", "Stromrechnung Zählerstand 1200 kWh", "energie"),
        ("doc.pdf", "Hauptuntersuchung TÜV DEKRA Fahrzeugschein", "auto"),
        ("doc.pdf", "Kassenbon Bestellbestätigung Garantie", "beleg"),
    ],
)
def test_builtin_rules_match_common_document_types(path, text, expected):
    assert expected in classify(path, [text])


def test_false_positive_guards_and_multi_tag():
    assert classify("notes.pdf", ["Please send to my iban soon"]) == set()
    assert (
        classify(
            "letter.pdf",
            ["Mit freundlichen Grüßen Muster GmbH IBAN DE1234567890 BIC COBADEFFXXX"],
        )
        == set()
    )
    invoice_tags = classify(
        "bill.pdf",
        ["Rechnungsnummer 42 Gesamtbetrag 99 EUR IBAN DE1234567890 BIC COBADEFFXXX"],
    )
    assert "rechnung" in invoice_tags and "bank" not in invoice_tags
    assert classify("story.pdf", ["Once upon a time in the forest"]) == set()
    assert {"rechnung", "energie"} <= classify(
        "doc.pdf", ["Stromrechnung Rechnungsnummer 77 Zählerstand 400 kWh"]
    )
    assert {"steuer", "behorde"} <= classify(
        "doc.pdf", ["Steuerbescheid Finanzamt Aktenzeichen 55 Rechtsbehelfsbelehrung"]
    )
    assert "mahnung" in classify("mahnung_2025.pdf", ["kurzer text"])


def test_manual_tags_custom_cleanup_and_removed_survive_rescan(tmp_path, read):
    root = tmp_path / "pdfs"
    root.mkdir()
    pdf = root / "bill.pdf"
    pdf.write_text("Rechnungsnummer 10 Gesamtbetrag 50 EUR", encoding="utf-8")

    with TestClient(create_app(root, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        doc = client.get("/api/documents").json()["results"][0]
        assert doc["tags"] == ["rechnung"]

        # Add a custom tag and a built-in tag manually.
        assert client.post(f"/api/documents/{doc['id']}/tags", json={"tag": "Privat 2026"}).json()[
            "tags"
        ] == ["privat-2026", "rechnung"]
        # Remove auto-assigned built-in tag; rescan must not bring it back.
        assert client.delete(f"/api/documents/{doc['id']}/tags/rechnung").json()["tags"] == [
            "privat-2026"
        ]
        # Force re-index by changing file content.
        pdf.write_text("Rechnungsnummer 10 Gesamtbetrag 99 EUR", encoding="utf-8")
        client.post("/api/scan")
        client.app.state.scanner.wait()
        doc_after = client.get("/api/documents").json()["results"][0]
        assert doc_after["tags"] == ["privat-2026"]

        # Re-adding the removed built-in tag works as manual.
        assert client.post(f"/api/documents/{doc['id']}/tags", json={"tag": "rechnung"}).json()[
            "tags"
        ] == ["privat-2026", "rechnung"]

        # Removing the last use of a custom tag deletes the orphan tag definition.
        assert client.delete(f"/api/documents/{doc['id']}/tags/privat-2026").json()["tags"] == [
            "rechnung"
        ]
        slugs = {t["slug"] for t in client.get("/api/tags").json()["tags"]}
        assert "privat-2026" not in slugs

        # Error cases.
        assert client.post("/api/documents/999/tags", json={"tag": "bank"}).status_code == 404
        bad = client.post(f"/api/documents/{doc['id']}/tags", json={"tag": " / "})
        assert bad.status_code == 400
        assert client.delete("/api/documents/999/tags/bank").status_code == 404


def test_outdated_tags_version_is_retagged_without_reextracting(tmp_path, monkeypatch):
    root = tmp_path / "pdfs"
    root.mkdir()
    pdf = root / "doc.pdf"
    pdf.write_text("Kontoauszug ING-DiBa Girokonto", encoding="utf-8")
    calls = []

    def extract(path):
        calls.append(path.name)
        return [path.read_text(encoding="utf-8")]

    monkeypatch.setattr(index, "extract_pages", extract)
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"x"))

    with TestClient(create_app(root, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        doc_id = client.get("/api/documents").json()["results"][0]["id"]
        assert calls == ["doc.pdf"]

        with connect(client.app.state.scanner.database) as db:
            db.execute("DELETE FROM document_tags WHERE doc_id = ?", (doc_id,))
            db.execute("UPDATE documents SET tags_version = 0 WHERE id = ?", (doc_id,))

        calls.clear()
        client.post("/api/scan")
        client.app.state.scanner.wait()
        assert calls == []
        assert client.get("/api/documents").json()["results"][0]["tags"] == ["bank"]


def test_tag_counts_deduplicate_identical_files(db):
    id1 = store(db, "a.pdf", 10, 100, ["Kontoauszug ING-DiBa"], content="same")
    store(db, "b.pdf", 10, 200, ["Kontoauszug ING-DiBa"], content="same")
    by_slug = {t["slug"]: t["count"] for t in list_tags(db, {id1})}
    assert by_slug["bank"] == 1


def test_slash_tag_search_and_percentage_rules(db):
    store(db, "bank-new.pdf", 1, 300, ["Kontoauszug ING-DiBa some text"])
    store(db, "bank-old.pdf", 1, 100, ["Kontoauszug Sparkasse"])
    store(db, "power.pdf", 1, 200, ["Stromrechnung Rechnungsnummer 1 Zählerstand 50"])
    store(db, "tax.pdf", 1, 400, ["Steuerbescheid Finanzamt Aktenzeichen 9"])

    # Tag + term search.
    res = search(db, "/bank ing-diba")
    assert [(h["name"], h["match"]) for h in res["results"]] == [("bank-new.pdf", 100)]
    assert res["tags"] == ["bank"]
    assert res["ignored"] == []

    # Tag-only search returns newest first with match=None.
    only_bank = search(db, "/bank")
    assert [(h["name"], h["match"]) for h in only_bank["results"]] == [
        ("bank-new.pdf", None),
        ("bank-old.pdf", None),
    ]

    # /<tag> filter does not dilute ignored-word match percentage.
    pct = search(db, "/bank no text")
    assert [(h["name"], h["match"]) for h in pct["results"]] == [("bank-new.pdf", 71)]
    assert pct["ignored"] == ["no"]

    # Bare "/" is ignored cleanly without lowering percentage or appearing in ignored.
    bare = search(db, "/ ing-diba")
    assert [(h["name"], h["match"]) for h in bare["results"]] == [("bank-new.pdf", 100)]
    assert bare["ignored"] == []

    # Multi-tag filtering and alias/diacritic resolution.
    assert [h["name"] for h in search(db, "/rechnung /energie")["results"]] == ["power.pdf"]
    assert [h["name"] for h in search(db, "/behörde")["results"]] == ["tax.pdf"]
    assert [h["name"] for h in search(db, "/authority")["results"]] == ["tax.pdf"]
    assert [h["name"] for h in search(db, "/steuer /behorde")["results"]] == ["tax.pdf"]

    # Unknown tag returns empty list.
    assert search(db, "/doesnotexist")["results"] == []

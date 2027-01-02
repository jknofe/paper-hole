"""Tests for browser PDF upload endpoint, validation, deduplication, and confinement."""

import io
import zipfile
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from paper_hole import index, upload
from paper_hole.api import create_app


@pytest.fixture
def poppler(monkeypatch):
    def extract(pdf):
        content = pdf.read_bytes()
        if b"broken" in content:
            return None
        return [content.decode("utf-8", errors="ignore")]

    monkeypatch.setattr(index, "extract_pages", extract)
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"img"))


def test_raw_upload_indexes_tags_serves_bundles_and_survives_rescan(tmp_path, poppler):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    body = b"%PDF-1.4\nRechnungsnummer 55 Gesamtbetrag 30 EUR"
    expected_ms = int(datetime(2026, 6, 10, 12, 0, tzinfo=UTC).timestamp() * 1000)

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()
        res = client.post(
            "/api/documents/upload",
            params={"filename": "Invoice_2026.pdf", "modified": expected_ms},
            content=body,
            headers={"Content-Type": "application/pdf"},
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["imported"] == 1
        assert payload["duplicates"] == 0
        assert payload["rejected"] == 0
        doc_id = payload["ids"][0]

        docs = client.get("/api/documents").json()["results"]
        assert len(docs) == 1
        assert docs[0]["name"] == "Invoice_2026.pdf"
        assert docs[0]["modified"] == expected_ms
        assert "rechnung" in docs[0]["tags"]

        assert client.get(f"/api/documents/{doc_id}/file").content == body
        assert client.get(f"/api/documents/{doc_id}/thumb").content == b"img"

        bundle_res = client.post("/api/bundle", json={"ids": [doc_id]})
        assert bundle_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(bundle_res.content)) as zf:
            assert zf.read("Invoice_2026.pdf") == body

        # Folder rescan must never remove source='upload' documents.
        client.post("/api/scan")
        client.app.state.scanner.wait()
        with index.connect(client.app.state.scanner.database) as db:
            row = db.execute("SELECT source FROM documents WHERE id = ?", (doc_id,)).fetchone()
        assert row["source"] == "upload"
        assert len(client.get("/api/documents").json()["results"]) == 1


def test_multipart_upload_filters_invalid_and_deduplicates_across_sources(tmp_path, poppler):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    folder_pdf = b"%PDF-1.4\nExisting Folder PDF"
    (pdf_root / "folder.pdf").write_bytes(folder_pdf)
    email_pdf = b"%PDF-1.4\nExisting Email PDF"
    fresh_pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\r\n\x00\xffFresh Binary PDF"
    data_dir = tmp_path / "data"

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()
        # Seed an email-sourced document with its own SHA-256.
        with index.connect(client.app.state.scanner.database) as db:
            import hashlib

            index.store(
                db,
                "1/email/e.pdf",
                len(email_pdf),
                1_000_000_000,
                ["Existing Email PDF"],
                content=hashlib.sha256(email_pdf).hexdigest(),
                source="email",
            )

        res = client.post(
            "/api/documents/upload",
            files=[
                ("files", ("dup_folder.pdf", folder_pdf, "application/pdf")),
                ("files", ("dup_email.pdf", email_pdf, "application/pdf")),
                ("files", ("fresh.pdf", fresh_pdf, "application/octet-stream")),
                ("files", ("fresh_again.pdf", fresh_pdf, "application/pdf")),
                ("files", ("bad.pdf", b"not a pdf", "application/pdf")),
                ("files", ("notes.txt", b"%PDF-1.4 fake ext", "text/plain")),
            ],
        )
        assert res.status_code == 200
        assert res.json()["imported"] == 1
        assert res.json()["duplicates"] == 3
        assert res.json()["rejected"] == 2
        assert len(res.json()["ids"]) == 1
        assert client.get(f"/api/documents/{res.json()['ids'][0]}/file").content == fresh_pdf


def test_upload_sanitization_size_limit_errors_and_symlink_confinement(
    tmp_path, poppler, monkeypatch
):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    body = b"%PDF-1.4\nClean content"

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()

        # Missing filename on raw upload -> 400.
        assert client.post("/api/documents/upload", content=body).status_code == 400
        # Multipart with no file parts -> 400.
        assert client.post("/api/documents/upload", data={"note": "hello"}).status_code == 400
        # Empty raw PDF -> rejected cleanly.
        empty = client.post(
            "/api/documents/upload",
            params={"filename": "empty.pdf"},
            content=b"",
        )
        assert empty.status_code == 200 and empty.json()["rejected"] == 1

        # Path traversal filename is sanitized inside uploaded_pdfs/<hash16>/bill.pdf.
        res = client.post(
            "/api/documents/upload",
            params={"filename": "../../evil/bill.pdf"},
            content=body,
        )
        assert res.status_code == 200 and res.json()["imported"] == 1
        doc_id = res.json()["ids"][0]
        with index.connect(client.app.state.scanner.database) as db:
            row = db.execute("SELECT path FROM documents WHERE id = ?", (doc_id,)).fetchone()
        assert row["path"].endswith("/bill.pdf") and ".." not in row["path"]

        # Symlink replacing an uploaded PDF pointing outside uploaded_pdfs -> 404.
        secret = tmp_path / "secret.pdf"
        secret.write_bytes(b"%PDF-1.4 secret")
        stored = data_dir / "uploaded_pdfs" / row["path"]
        stored.unlink()
        stored.symlink_to(secret)
        assert client.get(f"/api/documents/{doc_id}/file").status_code == 404
        assert client.post("/api/bundle", json={"ids": [doc_id]}).status_code == 404

        # Exceeding MAX_UPLOAD_BYTES returns 413 and leaves no temp files behind.
        monkeypatch.setattr(upload, "MAX_UPLOAD_BYTES", 32)
        too_big = client.post(
            "/api/documents/upload",
            params={"filename": "big.pdf"},
            content=b"%PDF-1.4" + b"x" * 100,
        )
        assert too_big.status_code == 413
        leftovers = list((data_dir / "uploaded_pdfs").glob(".upload-*"))
        assert leftovers == []


def test_concurrent_duplicate_uploads_preserve_committed_file(tmp_path, poppler):
    from concurrent.futures import ThreadPoolExecutor

    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    data_dir = tmp_path / "data"
    body = b"%PDF-1.4\nConcurrent Invoice Bytes"

    with TestClient(create_app(pdf_root, data_dir)) as client:
        client.app.state.scanner.wait()
        scanner = client.app.state.scanner
        upload_root = data_dir / "uploaded_pdfs"
        upload_root.mkdir(parents=True, exist_ok=True)

        t1 = upload_root / ".upload-one"
        t2 = upload_root / ".upload-two"
        t1.write_bytes(body)
        t2.write_bytes(body)

        def run(temp):
            return upload.ingest_pdf_file(
                temp,
                "same.pdf",
                database=scanner.database,
                upload_root=upload_root,
                thumbs_dir=scanner.thumbs,
                scanner=scanner,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, [t1, t2]))

        statuses = sorted(status for status, _ in results)
        assert statuses == ["duplicate", "imported"]
        doc_id = next(doc_id for status, doc_id in results if status == "imported")
        assert client.get(f"/api/documents/{doc_id}/file").content == body

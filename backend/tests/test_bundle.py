"""Tests for ZIP bundle creation and POST /api/bundle."""

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from paper_hole import api, bundle, index
from paper_hole.api import create_app


@pytest.fixture
def read(monkeypatch):
    def extract(pdf):
        return [pdf.read_text(encoding="utf-8")]

    monkeypatch.setattr(index, "extract_pages", extract)
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"x"))


def _by_path(client: TestClient) -> dict[str, int]:
    return {hit["name"]: hit["id"] for hit in client.get("/api/documents").json()["results"]}


def test_bundle_returns_exact_bytes_and_cleans_up_temp_file(tmp_path, monkeypatch, read):
    root = tmp_path / "pdfs"
    root.mkdir()
    (root / "one.pdf").write_bytes(b"%PDF-1.4 one")
    (root / "two.pdf").write_bytes(b"%PDF-1.4 two")

    created: list[Path] = []
    real_build = bundle.build_bundle

    def tracked_build(files):
        archive = real_build(files)
        created.append(archive)
        return archive

    monkeypatch.setattr(api, "build_bundle", tracked_build)

    with TestClient(create_app(root, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        ids = _by_path(client)
        response = client.post("/api/bundle", json={"ids": [ids["one.pdf"], ids["two.pdf"]]})

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="paper-hole-bundle.zip"'
    assert response.headers["cache-control"] == "no-cache"

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == ["one.pdf", "two.pdf"]
        assert archive.read("one.pdf") == b"%PDF-1.4 one"
        assert archive.read("two.pdf") == b"%PDF-1.4 two"

    assert len(created) == 1
    assert not created[0].exists()


def test_bundle_disambiguates_colliding_and_case_only_names(tmp_path, read):
    root = tmp_path / "pdfs"
    (root / "sub1").mkdir(parents=True)
    (root / "sub2").mkdir(parents=True)
    (root / "bill.pdf").write_bytes(b"first")
    (root / "sub1" / "bill.pdf").write_bytes(b"second")
    (root / "sub2" / "BILL.pdf").write_bytes(b"third")

    with TestClient(create_app(root, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        hits = client.get("/api/documents").json()["results"]
        ids = [hit["id"] for hit in hits]
        # Duplicate IDs in the request are included only once.
        response = client.post("/api/bundle", json={"ids": ids + [ids[0]]})

    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert len(names) == 3
        assert len({name.casefold() for name in names}) == 3
        assert {archive.read(name) for name in names} == {b"first", b"second", b"third"}


def test_bundle_rejects_invalid_missing_and_escaped_files(tmp_path, read):
    root = tmp_path / "pdfs"
    root.mkdir()
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"secret")
    (root / "ok.pdf").write_bytes(b"ok")

    with TestClient(create_app(root, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        ok_id = _by_path(client)["ok.pdf"]

        assert client.post("/api/bundle", json={"ids": []}).status_code == 400
        assert client.post("/api/bundle", json={"ids": [0]}).status_code == 400
        assert client.post("/api/bundle", json={"ids": [-3]}).status_code == 400
        too_many = list(range(1, bundle.MAX_BUNDLE_ITEMS + 2))
        assert client.post("/api/bundle", json={"ids": too_many}).status_code == 400
        assert client.post("/api/bundle", json={"ids": [999]}).status_code == 404

        (root / "ok.pdf").unlink()
        (root / "ok.pdf").symlink_to(secret)
        assert client.post("/api/bundle", json={"ids": [ok_id]}).status_code == 404

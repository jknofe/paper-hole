import os
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from paper_hole import index
from paper_hole.api import create_app


@pytest.fixture
def read(monkeypatch):
    """Stand in for Poppler: a file's bytes are its only page."""
    seen = []

    def extract(pdf):
        seen.append(pdf.name)
        content = pdf.read_bytes()
        return None if content == b"broken" else [content.decode()]

    monkeypatch.setattr(index, "extract_pages", extract)
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: target.write_bytes(b"x"))
    return seen


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "pdfs"
    (root / "sub").mkdir(parents=True)
    (root / "a.pdf").write_bytes(b"alpha")
    (root / "sub" / "B.PDF").write_bytes(b"broken")
    (root / "notes.txt").write_bytes(b"alpha")
    return root


def listed(client, query=""):
    result = client.get("/api/documents", params={"q": query}).json()
    return {hit["name"]: hit for hit in result["results"]}


def rescan(client):
    assert client.post("/api/scan").status_code == 202
    client.app.state.scanner.wait()
    return client.get("/api/scan").json()


def test_rescan_handles_added_changed_and_removed_files(tmp_path, folder, read):
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        documents = listed(client)
        assert {name: hit["state"] for name, hit in documents.items()} == {
            "a.pdf": "ok",
            "B.PDF": "error",
        }
        read.clear()
        before_rev = client.get("/api/scan").json()["revision"]
        unchanged = rescan(client)
        assert unchanged["total"] == 0 and unchanged["revision"] == before_rev and read == []

        (folder / "c.pdf").write_bytes(b"gamma")
        (folder / "a.pdf").write_bytes(b"omega, longer")
        (folder / "sub" / "B.PDF").unlink()
        status = rescan(client)
        assert (status["done"], status["total"], status["error"]) == (2, 2, None)
        assert status["revision"] > before_rev
        assert sorted(read) == ["a.pdf", "c.pdf"]
        assert set(listed(client)) == {"a.pdf", "c.pdf"}
        assert set(listed(client, "omega")) == {"a.pdf"}
        assert listed(client, "alpha") == {}

    # The index outlives the process.
    read.clear()
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        assert set(listed(client)) == {"a.pdf", "c.pdf"} and read == []


def test_copies_are_listed_once(tmp_path, folder, read):
    (folder / "a (2).pdf").write_bytes(b"alpha")
    os.utime(folder / "a.pdf", (1000, 1000))
    os.utime(folder / "a (2).pdf", (1000, 1000))
    (folder / "sub" / "a.pdf").write_bytes(b"alpha")
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        for query in ("", "alpha", "alpga"):
            results = client.get("/api/documents", params={"q": query}).json()["results"]
            copies = [(hit["name"], hit["modified"]) for hit in results if hit["name"] != "B.PDF"]
            assert copies == [("a.pdf", 1_000_000)]

        # Another copy takes over when the listed one goes.
        (folder / "a.pdf").unlink()
        rescan(client)
        assert set(listed(client, "alpha")) == {"a (2).pdf"}


def test_an_index_without_hashes_is_completed(tmp_path, folder, read):
    (folder / "copy.pdf").write_bytes(b"alpha")
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        ids = {hit["id"] for hit in listed(client).values()}
    with index.connect(tmp_path / "data" / "index.sqlite") as db:
        db.execute("ALTER TABLE documents DROP COLUMN hash")
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        assert {hit["id"] for hit in listed(client).values()} == ids and len(ids) == 2


def test_missing_folder_keeps_the_index(tmp_path, folder, read):
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        shutil.rmtree(folder)
        assert rescan(client)["error"] == "no folder"
        assert len(listed(client)) == 2


def test_files_are_served_by_id_with_ranges_and_their_name(tmp_path, folder, read):
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        url = f"/api/documents/{listed(client)['a.pdf']['id']}"
        assert client.get(f"{url}/file").content == b"alpha"
        part = client.get(f"{url}/file", headers={"Range": "bytes=1-2"})
        assert (part.status_code, part.content) == (206, b"lp")
        download = client.get(f"{url}/file", params={"download": 1})
        assert download.headers["content-disposition"] == 'attachment; filename="a.pdf"'
        assert client.get(f"{url}/thumb").content == b"x"
        assert client.get("/api/documents/999/file").status_code == 404

        # A link that replaces a file later must not lead out of the folder.
        secret = tmp_path / "secret"
        secret.write_bytes(b"secret")
        (folder / "a.pdf").unlink()
        (folder / "a.pdf").symlink_to(secret)
        assert client.get(f"{url}/file").status_code == 404


def test_unreadable_pdf_is_an_error_and_has_no_thumbnail(tmp_path):
    (tmp_path / "junk.pdf").write_bytes(b"not a pdf")
    assert index.extract_pages(tmp_path / "junk.pdf") is None
    index.render_thumbnail(tmp_path / "junk.pdf", tmp_path / "1.jpg")
    assert not (tmp_path / "1.jpg").exists()


def test_browsers_ask_for_a_new_page_after_an_update(tmp_path, folder, read):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("page")
    with TestClient(create_app(folder, tmp_path / "data", static)) as client:
        page = client.get("/")
    assert page.text == "page"
    assert page.headers["cache-control"] == "no-cache"


def test_periodic_rescan_picks_up_new_files(tmp_path, folder, read):
    with TestClient(create_app(folder, tmp_path / "data", scan_interval=0.05)) as client:
        scanner = client.app.state.scanner
        scanner.wait()
        (folder / "later.pdf").write_bytes(b"delta")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if "later.pdf" in listed(client):
                break
            time.sleep(0.02)
        assert "later.pdf" in listed(client)
    assert not scanner._timer_thread.is_alive()


def test_zero_scan_interval_disables_periodic_thread(tmp_path, folder, read):
    with TestClient(create_app(folder, tmp_path / "data", scan_interval=0)) as client:
        client.app.state.scanner.wait()
        assert client.app.state.scanner._timer_thread is None


def test_import_endpoint_is_removed(tmp_path, folder, read):
    with TestClient(create_app(folder, tmp_path / "data")) as client:
        client.app.state.scanner.wait()
        assert client.post("/api/import").status_code == 404

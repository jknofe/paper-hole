import asyncio
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from paper_hole import index
from paper_hole.api import create_app
from paper_hole.importing import safe_stem, save

PDF = b"%PDF-1.7 content"
MODIFIED = 1_700_000_000_000


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(index, "extract_pages", lambda pdf: ["alpha"])
    monkeypatch.setattr(index, "render_thumbnail", lambda pdf, target: None)
    (tmp_path / "library" / "import").mkdir(parents=True)
    app = create_app(
        tmp_path / "library", tmp_path / "data", imports=tmp_path / "library" / "import"
    )
    with TestClient(app) as client:
        client.app.state.scanner.wait()
        yield client


def upload(client, name="Müller.pdf", content=PDF, month=11, **headers):
    return client.post(
        "/api/import",
        params={"year": 2023, "month": month, "modified": MODIFIED},
        headers={"Content-Type": "application/pdf", "X-File-Name": quote(name), **headers},
        content=content,
    )


def files(tmp_path):
    root = tmp_path / "library" / "import"
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_import_is_filed_by_date_and_listed(client, tmp_path):
    assert upload(client).status_code == 201
    assert files(tmp_path) == ["2023/11/Müller.pdf"]
    assert (tmp_path / "library/import/2023/11/Müller.pdf").read_bytes() == PDF
    client.post("/api/scan")
    client.app.state.scanner.wait()
    (hit,) = client.get("/api/documents").json()["results"]
    assert (hit["name"], hit["modified"]) == ("Müller.pdf", MODIFIED)


def test_a_taken_name_gets_a_number_and_nothing_is_overwritten(client, tmp_path):
    for content in (PDF, PDF + b"2", PDF + b"3"):
        assert upload(client, "a.pdf", content).status_code == 201
    assert files(tmp_path) == ["2023/11/a (2).pdf", "2023/11/a (3).pdf", "2023/11/a.pdf"]
    assert (tmp_path / "library/import/2023/11/a.pdf").read_bytes() == PDF


def test_a_pdf_that_is_already_there_is_not_saved_again(client, tmp_path):
    assert upload(client, "a.pdf").status_code == 201
    # Before a scan, and under another name and month.
    assert upload(client, "a.pdf").status_code == 200
    assert upload(client, "b.pdf", month=10).status_code == 200
    assert files(tmp_path) == ["2023/11/a.pdf"]

    # Files that did not come from an import count too, once they are scanned.
    (tmp_path / "library" / "own.pdf").write_bytes(PDF + b"own")
    client.post("/api/scan")
    client.app.state.scanner.wait()
    assert upload(client, "c.pdf", PDF + b"own").status_code == 200
    assert files(tmp_path) == ["2023/11/a.pdf"]

    # A file that is gone from the folder can be imported again.
    (tmp_path / "library" / "own.pdf").unlink()
    assert upload(client, "c.pdf", PDF + b"own").status_code == 201
    assert files(tmp_path) == ["2023/11/a.pdf", "2023/11/c.pdf"]


def test_only_pdfs_with_a_valid_date_are_saved(client, tmp_path):
    assert upload(client, content=b"hello").status_code == 415
    assert upload(client, content=b"").status_code == 415
    assert upload(client, month=13).status_code == 422
    # Another website can send text/plain here without asking, but not a PDF.
    assert upload(client, **{"Content-Type": "text/plain"}).status_code == 415
    assert files(tmp_path) == []


def test_names_cannot_lead_out_of_the_folder(client, tmp_path):
    assert upload(client, "../../../evil.pdf").status_code == 201
    assert files(tmp_path) == ["2023/11/evil.pdf"]


@pytest.mark.parametrize(
    ("name", "stem"),
    [
        ("Rechnung 1.PDF", "Rechnung 1"),
        ("C:\\scans\\a.pdf", "a"),
        ("..pdf", "document"),
        (".hidden.pdf", "hidden"),
        ("a\x00\nb.pdf", "ab"),
        ("ü" * 150 + ".pdf", "ü" * 100),
    ],
)
def test_safe_stem(name, stem):
    assert safe_stem(name) == stem


def test_a_broken_off_upload_leaves_no_file(tmp_path):
    async def chunks():
        yield PDF + b"x" * 1024
        raise ConnectionError

    with pytest.raises(ConnectionError):
        asyncio.run(save(tmp_path, "a.pdf", 2023, 11, 1, chunks()))
    assert not list(tmp_path.rglob("*.pdf"))


def test_a_scan_asked_for_during_a_scan_runs_afterwards(client):
    scanner = client.app.state.scanner
    before = scanner.status()["finished"]
    with scanner._lock:
        scanner._status["running"] = True
    scanner.start()
    scanner._run()
    status = scanner.status()
    assert (status["finished"], status["running"]) == (before + 2, False)

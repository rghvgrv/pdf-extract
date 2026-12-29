"""The local API against other websites open in the same browser, and files taken out of an untrusted
PDF. No worker is started, no model is loaded."""
import pymupdf
import pytest

from pdf_extract.facts import pdf_facts
from pdf_extract.runlog import Run
from tests.ui.helpers import EMBEDDED
from ui.server import setup_check

OWN = "http://127.0.0.1"
SCRIPT = b"<script>fetch('/api/jobs')</script>"


@pytest.fixture(autouse=True)
def no_hardware_check(monkeypatch):
    monkeypatch.setattr(setup_check, "hardware", dict)      # takes seconds, not needed here


@pytest.fixture
def held(client, fake_memory):
    fake_memory.manager = 0.1           # jobs stay queued: no real worker starts
    return client


def submit(client, **headers):
    return client.post("/api/jobs", files=[("files", (EMBEDDED.name, EMBEDDED.read_bytes(), "application/pdf"))],
                       headers={k.replace("_", "-"): v for k, v in headers.items()})


@pytest.mark.parametrize("headers", [
    {"origin": "https://evil.example", "sec_fetch_site": "cross-site"},
    {"origin": "https://evil.example"},
    {"origin": "null"},                                                     # a sandboxed frame
    {"origin": "http://127.0.0.1:3000", "sec_fetch_site": "same-site"},     # another local app
    {"origin": "https://127.0.0.1"},
    {"sec_fetch_site": "cross-site"},
])
def test_other_sites_cannot_change_anything(held, headers):
    r = submit(held, **headers)
    assert r.status_code == 403, r.text
    assert held.get("/api/jobs").json() == []


def test_every_changing_method_is_covered(held):
    job, = submit(held).json()
    evil = {"origin": "https://evil.example"}
    for method, path in (("POST", "/cancel"), ("POST", "/start"), ("POST", "/retry"), ("DELETE", "")):
        assert held.request(method, f"/api/jobs/{job['id']}{path}", headers=evil).status_code == 403
    assert [j["status"] for j in held.get("/api/jobs").json()] == ["queued"]


@pytest.mark.parametrize("headers", [
    {},                                                                     # curl, a script
    {"origin": OWN, "sec_fetch_site": "same-origin"},
    {"origin": "http://localhost:5173", "host": "localhost:5173", "sec_fetch_site": "same-origin"},      # npm run dev
])
def test_the_app_itself_and_scripts_still_work(held, headers):
    assert submit(held, **headers).status_code == 201


@pytest.mark.parametrize("host, status", [
    ("127.0.0.1:8765", 200), ("localhost:8765", 200), ("localhost", 200),
    ("evil.example", 400), ("evil.example:8765", 400), ("127.0.0.1.evil.example", 400), ("localhost.evil.example", 400)])
def test_only_local_host_names(client, host, status):
    """A foreign name that resolves to 127.0.0.1 (DNS rebinding) gets nothing, also not by GET."""
    for path in ("/api/jobs", "/"):
        assert client.get(path, headers={"host": host}).status_code == status


@pytest.fixture
def files(client, tmp_path):
    """files(name) -> the response for a file in a finished job's output folder."""
    folder = tmp_path / "run"
    (folder / "attachments").mkdir(parents=True)
    client.app.state.store.insert({"id": "j", "filename": "a.pdf", "status": "done", "output_dir": str(folder)})

    def get(name):
        (folder / name).write_bytes(SCRIPT)
        return client.get(f"/api/jobs/j/files/{name}")
    return get


@pytest.mark.parametrize("name", ["evil.html", "evil.HTM", "evil.svg", "evil.xhtml", "evil.xml", "evil.js", "evil.mht",
                                  "evil", "evil.png.html"])
def test_other_files_are_downloaded_never_shown(files, name):
    r = files(f"attachments/{name}")
    assert r.status_code == 200 and r.content == SCRIPT
    assert r.headers["content-disposition"] == f'attachment; filename="{name}"'
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("name, kind", [
    ("image_1.png", "image/png"), ("photo.JPG", "image/jpeg"), ("rebuilt.pdf", "application/pdf"),
    ("document.json", "application/json"), ("table_1.csv", "text/csv; charset=utf-8"),
    ("document.md", "text/plain; charset=utf-8"), ("table_chunks.jsonl", "text/plain; charset=utf-8")])
def test_the_run_s_own_files_open_in_the_browser(files, name, kind):
    """With a fixed type each: Windows takes them from the registry, where any program can change them."""
    r = files(name)
    assert r.status_code == 200 and "content-disposition" not in r.headers
    assert r.headers["content-type"] == kind and r.headers["x-content-type-options"] == "nosniff"


def test_attachments_of_the_same_name_are_all_kept(tmp_path):
    pdf = pymupdf.open()
    pdf.new_page()
    for i, name in enumerate(["note.txt", "note.txt", "NOTE.txt", "a/b?.txt", "a/b*.txt"]):
        pdf.embfile_add(f"file {i}", f"text {i}".encode(), filename=name)
    pdf.save(tmp_path / "in.pdf")
    with pymupdf.open(tmp_path / "in.pdf") as pdf:
        found = pdf_facts(pdf, tmp_path / "in.pdf", tmp_path / "attachments", Run("t"))["attachments"]
    assert [(tmp_path / a["file"]).read_text() for a in found] == [f"text {i}" for i in range(5)]
    assert [a["file"] for a in found][:2] == ["attachments/note.txt", "attachments/note_2.txt"]

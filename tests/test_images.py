"""File names of the pictures (pdf_extract/images.py): no Docling, no models, the vision answer is made up."""
from types import SimpleNamespace

from PIL import Image

from pdf_extract import images
from pdf_extract.config import Settings
from pdf_extract.markdown import image_markdown


def picture(cells):
    """A 128 x 128 picture, black in these cells of a 4 x 4 grid."""
    im = Image.new("RGB", (128, 128), "white")
    for c in cells:
        im.paste("black", (c % 4 * 32, c // 4 * 32, c % 4 * 32 + 32, c // 4 * 32 + 32))
    return im


A, B, C, D = picture([0, 1, 2, 3]), picture([0, 5, 10, 15]), picture([12, 13, 14, 15]), picture([2, 6, 7, 11])


def process(tmp_path, monkeypatch, pictures, decorative):
    def ask_vision(image, hint, model):
        return {"imageType": "decorative" if any(image is d for d in decorative) else "photo"}
    monkeypatch.setattr(images, "ask_vision", ask_vision)
    quiet = SimpleNamespace(each=lambda items, what: enumerate(items, 1), info=lambda m: None,
                            warn=lambda m: None, error=lambda m: None)
    items = [SimpleNamespace(prov=[], captions=[], children=[], get_image=lambda doc, im=im: im) for im in pictures]
    (tmp_path / "images").mkdir()
    return images.process_images(items, SimpleNamespace(pages={}), [], [], False, {"images": tmp_path / "images"},
                                 None, Settings(ocr=False), quiet)


def test_a_decorative_picture_shares_no_file_with_a_kept_one(tmp_path, monkeypatch):
    pictures = [A, B, C, B.copy(), D]           # B is decorative, and printed again
    entries, counts = process(tmp_path, monkeypatch, pictures, [B])
    assert [e["status"] for e in entries] == ["ok", "decorative", "ok", "duplicate", "ok"]
    assert counts["ok"] == 3 and counts["decorative"] == 1
    files = [e["file"] for e in entries]
    assert len(set(files)) == 5, files
    for e, im in zip(entries, pictures):        # every entry's file is its own picture
        assert Image.open(tmp_path / e["file"]).tobytes() == im.tobytes(), e["file"]
    assert entries[3]["reason"] == f"same image as {files[1]}" and entries[3]["kind"] == "decorative"
    assert f"({files[2]})" in image_markdown(entries[2]) and image_markdown(entries[1]) == ""


def test_names_without_decorative_pictures(tmp_path, monkeypatch):
    entries, _ = process(tmp_path, monkeypatch, [A, C, D], [])
    assert [e["file"] for e in entries] == ["images/image_1.png", "images/image_2.png", "images/image_3.png"]

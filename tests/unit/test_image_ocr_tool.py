"""`image.ocr` reads text out of an image; `payload.jsfuck` writes a payload.

The OCR arguments are checked here without a backend, and the recognition
itself is only asserted when this machine actually has one -- the tool must
degrade to a clear message, not a crash, when it does not.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

from ctf_harness.tools import jsfuck
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor, _ocr_site_dir, _ocr_variants
from ctf_harness.tools.workspace import Workspace


def _executor(tmp_path: Path) -> SandboxExecutor:
    return SandboxExecutor(Workspace(tmp_path),  # type: ignore[arg-type]
                          ArtifactStore(tmp_path / "artifacts", "R-test"),
                          None, None)  # type: ignore[arg-type]


def _captcha(tmp_path: Path, text: str = "A7K2") -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (170, 60), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
    for index, char in enumerate(text):
        draw.text((10 + index * 27, 10), char, fill="black", font=font)
    target = tmp_path / "cap.png"
    image.save(target)
    return target.read_bytes()


def test_path_and_base64_are_mutually_exclusive(tmp_path: Path):
    result = _executor(tmp_path).execute("image.ocr", {"path": "cap.png", "data_base64": "AA=="}).result
    assert result.status.value == "invalid_arguments"


def test_a_missing_file_is_an_argument_error(tmp_path: Path):
    result = _executor(tmp_path).execute("image.ocr", {"path": "nope.png"}).result
    assert result.status.value == "invalid_arguments"


def test_a_file_that_is_not_an_image_is_an_argument_error(tmp_path: Path):
    (tmp_path / "notes.png").write_text("this is not a png")
    result = _executor(tmp_path).execute("image.ocr", {"path": "notes.png"}).result
    assert result.status.value == "invalid_arguments"


def test_three_preprocessed_variants_come_back(tmp_path: Path):
    variants = _ocr_variants(_captcha(tmp_path))
    assert set(variants) == {"original", "scale2x", "binary"}
    assert all(blob.startswith(b"\x89PNG") for blob in variants.values())


def test_the_payload_tool_writes_a_charset_clean_file(tmp_path: Path):
    result = _executor(tmp_path).execute("payload.jsfuck", {"code": 'alert("XSS")'}).result
    assert result.status.value == "ok"
    payload = json.loads(result.summary)
    assert payload["charset_ok"] is True
    written = (tmp_path / payload["path"]).read_text()
    assert written == jsfuck.encode('alert("XSS")')
    assert set(written) <= set("[]()!+")


def test_the_payload_tool_rejects_empty_code(tmp_path: Path):
    result = _executor(tmp_path).execute("payload.jsfuck", {"code": "  "}).result
    assert result.status.value == "invalid_arguments"


def test_ocr_reads_a_captcha_when_a_backend_exists(tmp_path: Path):
    import shutil

    _captcha(tmp_path)
    if not _ocr_site_dir().is_dir() and shutil.which("tesseract") is None:
        result = _executor(tmp_path).execute("image.ocr", {"path": "cap.png"}).result
        assert result.status.value == "execution_error"
        assert "逻辑缺陷" in result.summary
        return
    result = _executor(tmp_path).execute(
        "image.ocr", {"data_base64": base64.b64encode((tmp_path / "cap.png").read_bytes()).decode(),
                      "charset": "0123456789ABCDEF"}).result
    assert result.status.value == "ok", result.summary
    payload = json.loads(result.summary)
    assert payload["backend"] in {"rapidocr", "tesseract"}
    assert payload["text"], payload
    assert set(payload["text_in_charset"]) <= set("0123456789ABCDEF")

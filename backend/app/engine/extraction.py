"""Turns any supported file into one shape: {"text", "tables", "pages", "method"}.

Structured files are read directly, in a separate process. Only scans and photos need text recognition.
"""

from ..integrations.ocr import OcrUnavailable, ocr_provider
from .isolation import read_native
from .native import Unreadable

SUPPORTED = {"pdf", "docx", "xlsx", "csv", "txt", "eml", "jpg", "jpeg", "png", "tif", "tiff"}
IMAGES = {"jpg", "jpeg", "png", "tif", "tiff"}


def matches_type(extension: str, data: bytes) -> bool:
    """Check the first bytes, so a renamed file isn't accepted under the wrong type."""
    head = data[:1024]
    if extension == "pdf":
        return b"%PDF-" in head
    if extension in ("docx", "xlsx"):
        return head.startswith(b"PK\x03\x04")
    if extension in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if extension == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in ("tif", "tiff"):
        return head[:4] in (b"II*\x00", b"MM\x00*")
    return extension in SUPPORTED and b"\x00" not in head


def extract(extension: str, data: bytes) -> dict:
    try:
        if extension in IMAGES:
            return ocr_provider().read(data, extension)
        result = read_native(extension, data)
        if result.pop("scanned", False) or (not result["text"].strip() and not result["tables"]):
            return ocr_provider().read(data, extension)
        return result
    except OcrUnavailable as exc:
        raise Unreadable(f"{exc} Enter the order details from the document.") from exc

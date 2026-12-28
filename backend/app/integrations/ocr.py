"""Text recognition for scans and photos, with Azure Document Intelligence (layout model, v4.0).

API: https://learn.microsoft.com/rest/api/aiservices/document-models/analyze-document
The free tier (F0) reads only two pages per request, 4 MB per file and one request a second. A longer
PDF is sent in two-page parts. Nothing is ever dropped silently: if a page can't be read, a person
gets the whole document.
"""

import base64
import struct
import threading
import time
from typing import Protocol
from urllib.parse import urlsplit

from ..core.config import get_settings
from ..engine.isolation import split_pdf
from ..engine.native import MAX_PAGES
from . import http

API_VERSION = "2024-11-30"
NAME = "Text recognition"
FREE_PAGES_PER_REQUEST, FREE_BYTES, FREE_PDF_PAGES = 2, 4 * 1024 * 1024, 10
LOW_CONFIDENCE = 0.8
MAX_WAIT_SECONDS = 180


class OcrUnavailable(Exception):
    """The message is shown to the employee who enters the order instead."""


class OcrProvider(Protocol):
    def read(self, data: bytes, extension: str) -> dict:
        """Return {"text", "tables", "pages", "method", "uncertain"}, the same shape as the native readers."""
        ...


class NoOcr:
    def read(self, data: bytes, extension: str) -> dict:
        raise OcrUnavailable("This file is a scan or photo, and text recognition isn’t connected yet.")


def tiff_pages(data: bytes) -> int:
    """Count the images in a TIFF, because the free tier ignores everything after the second."""
    order = "<" if data[:2] == b"II" else ">"
    try:
        offset, count = struct.unpack_from(order + "I", data, 4)[0], 0
        while offset and count < 1000:
            entries = struct.unpack_from(order + "H", data, offset)[0]
            offset, count = struct.unpack_from(order + "I", data, offset + 2 + entries * 12)[0], count + 1
        return count
    except struct.error as exc:
        raise OcrUnavailable("This picture is damaged.") from exc


class AzureOcr:
    _pace = threading.Lock()
    _next_call = 0.0

    def __init__(self, endpoint: str, key: str, free: bool):
        self.endpoint, self._headers, self.free = endpoint.rstrip("/"), {"Ocp-Apim-Subscription-Key": key}, free

    def read(self, data: bytes, extension: str) -> dict:
        deadline = time.monotonic() + MAX_WAIT_SECONDS
        parts = [self._analyze(part, pages, deadline) for part, pages in self._parts(data, extension)]
        text = "\n".join(p.get("content", "") for p in parts)
        words = [w for p in parts for page in p.get("pages", []) for w in page.get("words", [])]
        uncertain = [w["content"] for w in words if w.get("confidence", 1) < LOW_CONFIDENCE]
        return {
            "text": text.replace("\x00", ""),
            "tables": [_grid(t) for p in parts for t in p.get("tables", [])],
            "pages": sum(len(p.get("pages", [])) for p in parts),
            "method": "azure-ocr",
            "uncertain": list(dict.fromkeys(uncertain))[:500],
        }

    def check(self) -> None:
        """Confirm the address and key. Reads no pages, so it costs nothing."""
        self._call("GET", f"{self.endpoint}/documentintelligence/info?api-version={API_VERSION}")

    def _parts(self, data: bytes, extension: str) -> list[tuple[bytes, int]]:
        limit = FREE_PAGES_PER_REQUEST if self.free else MAX_PAGES
        if extension == "pdf":
            parts = split_pdf(data, limit)
        else:
            parts = [(data, tiff_pages(data) if extension in ("tif", "tiff") else 1)]
        if not self.free:
            return parts
        pages = sum(n for _, n in parts)
        if pages > (FREE_PDF_PAGES if extension == "pdf" else FREE_PAGES_PER_REQUEST):
            raise OcrUnavailable(f"This scan has {pages} pages, too many for the free text recognition plan.")
        if any(len(part) > FREE_BYTES for part, _ in parts):
            raise OcrUnavailable("This scan is larger than 4 MB, too large for the free text recognition plan.")
        return parts

    def _analyze(self, data: bytes, pages: int, deadline: float) -> dict:
        url = f"{self.endpoint}/documentintelligence/documentModels/prebuilt-layout:analyze?api-version={API_VERSION}"
        accepted = self._call("POST", url, json={"base64Source": base64.b64encode(data).decode()})
        where = accepted.headers.get("operation-location", "")
        if urlsplit(where)[:2] != urlsplit(self.endpoint)[:2]:
            raise http.ServiceDown(f"{NAME} gave an unexpected answer.")
        pause = 2.0
        while time.monotonic() < deadline:
            time.sleep(pause)
            answer = self._call("GET", where).json()
            if answer["status"] == "succeeded":
                result = answer["analyzeResult"]
                if len(result.get("pages", [])) != pages:
                    raise OcrUnavailable("Text recognition read only some of the pages.")
                return result
            if answer["status"] == "failed":
                raise OcrUnavailable("Text recognition couldn’t read this file.")
            pause = min(pause * 1.6, 10)
        raise http.ServiceDown(f"{NAME} took too long.")

    def _call(self, method: str, url: str, **options):
        for attempt in range(4):
            if self.free:
                with AzureOcr._pace:
                    time.sleep(max(0.0, AzureOcr._next_call - time.monotonic()))
                    AzureOcr._next_call = time.monotonic() + 1.1
            try:
                return http.send(NAME, method, url, headers=self._headers, **options)
            except http.ServiceDown as exc:
                if exc.retry_after is None or exc.retry_after > 20 or attempt == 3:
                    raise
                time.sleep(exc.retry_after)
            except http.ServiceRefused as exc:
                if exc.status == 401:
                    raise http.ServiceDown(f"{NAME} refused the application’s key.") from exc
                if exc.status == 403:
                    message = "Text recognition refused this file. The monthly free pages may be used up."
                    raise OcrUnavailable(message) from exc
                raise OcrUnavailable("Text recognition couldn’t read this file.") from exc
        raise AssertionError("unreachable")


def _grid(table: dict) -> list[list[str]]:
    rows = [[""] * table["columnCount"] for _ in range(table["rowCount"])]
    for cell in table["cells"]:
        rows[cell["rowIndex"]][cell["columnIndex"]] = " ".join(cell.get("content", "").replace("\x00", "").split())
    return rows


def ocr_provider() -> OcrProvider:
    s = get_settings()
    if s.ocr_mode == "off":
        return NoOcr()
    assert s.ocr_endpoint and s.ocr_key
    return AzureOcr(s.ocr_endpoint, s.ocr_key.get_secret_value(), free=s.ocr_mode == "azure_free")

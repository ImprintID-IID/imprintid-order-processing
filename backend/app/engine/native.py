"""Reads the text and tables of customer files. Runs in its own process: see isolation.py.

Customer files are untrusted, so this module needs no settings, database or network.
"""

import csv
import io
import re
import zipfile
from collections.abc import Callable
from email import policy
from email.parser import BytesParser
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pypdf import PageObject

MAX_PAGES, MAX_CELLS, MAX_UNPACKED, MAX_TEXT = 200, 200_000, 200 * 1024 * 1024, 1_000_000


class Unreadable(Exception):
    """An employee has to look at this file. The message is shown to them."""


def _result(text: str, tables: list[list[list[str]]], method: str, pages: int = 1) -> dict:
    # PostgreSQL text can't hold NUL characters.
    clean = [[[c.replace("\x00", "") for c in row] for row in table] for table in tables if table]
    return {"text": text.replace("\x00", ""), "tables": clean, "pages": pages, "method": method}


def _check_zip(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
            raise ValueError("Archive is too large when unpacked")


def _pdf(data: bytes) -> dict:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > MAX_PAGES:
        raise Unreadable(f"This document has more than {MAX_PAGES} pages. Split it and upload the parts.")
    pages = [p.extract_text(extraction_mode="layout") or "" for p in reader.pages]
    result = _result("\n".join(pages), [], "native-pdf", len(reader.pages))
    # One scanned page among normal ones could hold order lines, so the whole file is then recognized.
    result["scanned"] = any(not t.strip() and _has_picture(p) for t, p in zip(pages, reader.pages, strict=True))
    return result


def _has_picture(page: "PageObject") -> bool:
    """A page without text that still shows something: a scan, or text drawn as shapes."""
    resources, contents = page.get("/Resources"), page.get_contents()
    pictures = resources.get_object().get("/XObject") if resources else None
    return bool(pictures and pictures.get_object()) or bool(contents and len(contents.get_data()) > 500)


def _word(data: bytes) -> dict:
    from docx import Document

    _check_zip(data)
    document = Document(io.BytesIO(data))
    tables = [[[c.text.strip() for c in row.cells] for row in t.rows] for t in document.tables]
    return _result("\n".join(p.text for p in document.paragraphs), tables, "native-word")


def _excel(data: bytes) -> dict:
    from openpyxl import load_workbook

    _check_zip(data)
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    tables, cells = [], 0
    for sheet in book.worksheets:
        rows = []
        for row in sheet.iter_rows(max_col=60, values_only=True):
            cells += len(row)
            if cells > MAX_CELLS:
                raise Unreadable("This spreadsheet is too large to be a purchase order.")
            values = ["" if c is None else str(c).strip() for c in row]
            if any(values):
                rows.append(values)
        tables.append(rows)
    return _result("\n".join("  ".join(v for v in r if v) for t in tables for r in t), tables, "native-excel")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _csv(data: bytes) -> dict:
    text = _decode(data)
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(text[:4096], ",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), dialect) if any(row)]
    except csv.Error as exc:
        raise ValueError("Invalid CSV") from exc
    return _result("\n".join("  ".join(v for v in r if v) for r in rows), [rows], "native-csv")


def _text(data: bytes) -> dict:
    return _result(_decode(data), [], "native-text")


def _email(data: bytes) -> dict:
    """Reads the message body. Attachments are separate documents and must be uploaded as such."""
    message = BytesParser(policy=policy.default).parsebytes(data)
    body = message.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    if body and body.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>|<[^>]+>", " ", text)
    names = [a.get_filename() or "attachment" for a in message.iter_attachments()]
    result = _result(text, [], "native-email")
    result["attachments"] = names
    return result


_READERS: dict[str, Callable[[bytes], dict]] = {
    "pdf": _pdf, "docx": _word, "xlsx": _excel, "csv": _csv, "txt": _text, "eml": _email,
}  # fmt: skip


def read(extension: str, data: bytes) -> dict:
    result = _READERS[extension](data)
    if len(result["text"]) + sum(len(c) for t in result["tables"] for row in t for c in row) > MAX_TEXT:
        raise Unreadable("This file has too much text to be a purchase order.")
    return result


def split_pdf(data: bytes, size: int) -> list[tuple[bytes, int]]:
    """Parts of at most `size` pages, each with its number of pages. The first part keeps short files as they are."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(data))
    pages = len(reader.pages)
    if pages > MAX_PAGES:
        raise Unreadable(f"This document has more than {MAX_PAGES} pages. Split it and upload the parts.")
    if pages <= size:
        return [(data, pages)]
    parts = []
    for start in range(0, pages, size):
        writer, out = PdfWriter(), io.BytesIO()
        chosen = reader.pages[start : start + size]
        for page in chosen:
            writer.add_page(page)
        writer.write(out)
        parts.append((out.getvalue(), len(chosen)))
    return parts

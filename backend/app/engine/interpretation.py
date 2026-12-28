"""Turns extracted text into purchase order fields.

These are fixed rules: labels such as "PO Number:" and table headings such as "Qty". reading.py uses
them when no language model is connected. The result holds only what the document says. Business
Central codes are never decided here.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

LARGEST = Decimal(10) ** 9  # longer numbers are account or phone numbers, not quantities or prices
SIZES = ["XS", "S", "M", "L", "XL", "2XL", "3XL", "4XL", "5XL"]
_SIZE_NAMES = {
    "XXL": "2XL", "XXXL": "3XL", "SMALL": "S", "MEDIUM": "M", "MED": "M", "LARGE": "L", "X-LARGE": "XL",
    "EXTRA LARGE": "XL", "SM": "S", "LG": "L",
}  # fmt: skip
_COLUMNS = {
    "code": r"item( ?(no|number|code|#))?\.?|sku|product( ?(no|code|#))?|part( ?(no|number|#))?\.?|style( ?#)?",
    "description": r"(item )?description|product name|item name|details",
    "color": r"colou?r",
    "size": r"size",
    "both": r"colou?r ?(/|&|and) ?size",
    "quantity": r"qty\.?|quantity|pcs|units",
    "price": r"(unit )?(price|cost)( ?(each|ea))?|each|rate",
    "imprint": r"imprint( ?location)?|decoration|logo( location)?",
}
_LABELS = {
    "po_number": r"(?:purchase order|p\.?o\.?)\s*(?:number|no\.?|num|#)\s*[:#]?\s*"
    r"((?:p\.?o\.?\s+)?[A-Za-z0-9][\w./-]{1,60})",
    "customer_name": r"^[ \t]*(?:customer|company|bill(?:ed)? to|sold to)(?: name)?\s*:\s*(\S.*)",
    "account_number": r"^[ \t]*(?:account|customer)\s*(?:number|no\.?|#)\s*:?\s*(\S+)",
    "requested_delivery": r"(?:in[- ]hands?|required|delivery|need(?:ed)?)(?: date| by)*\s*:\s*([\w/,. -]{6,24})",
}


def normalize_size(text: str) -> str:
    value = " ".join(text.upper().split())
    return _SIZE_NAMES.get(value, value)


def number(text: str) -> Decimal | None:
    cleaned = re.sub(r"[^\d.\-]", "", text.replace(",", ""))
    try:
        value = Decimal(cleaned)
        return value if value.is_finite() and abs(value) < LARGEST else None
    except InvalidOperation:
        return None


def read_date(text: str) -> str | None:
    text = text.strip().rstrip(".")
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text[:24].strip(), pattern).date().isoformat()
        except ValueError:
            continue
    return None


def _column(cell: str) -> str | None:
    text = " ".join(cell.lower().split())
    for name, pattern in _COLUMNS.items():
        if re.fullmatch(pattern, text):
            return name
    return f"size:{normalize_size(cell)}" if normalize_size(cell) in SIZES else None


def _tidy(text: str) -> str:
    """Shorten long gaps. They say nothing, and patterns with several optional spaces get very slow on them."""
    lines: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"[^\S\t]{20,}", " " * 20, line).rstrip()
        if line or not lines or lines[-1]:
            lines.append(line)
    return "\n".join(lines)


def _text_table(text: str) -> list[list[str]]:
    """Split lines on tabs, pipes or wide gaps, as a PDF's text layout shows columns."""
    return [
        [c.strip() for c in re.split(r"\t|\s*\|\s*|\s{2,}", line.strip().strip("|"))]
        for line in text.splitlines()
        if line.strip()
    ]


def _lines_from(table: list[list[str]]) -> list[dict]:
    lines: list[dict] = []
    columns: list[str | None] = []
    for row in table:
        found = [_column(c) for c in row]
        named = {c for c in found if c and not c.startswith("size:")}
        has_sizes = any(c and c.startswith("size:") for c in found)
        if named & {"code", "description"} and ("quantity" in named or has_sizes):
            columns = found
            continue
        if not columns:
            continue
        # A row with a different shape, such as a total, ends the table.
        if len(row) < len([c for c in columns if c]) - 1 or re.match(r"(?i)\s*(sub)?total|ship to", row[0]):
            if lines:
                break
            continue
        cells = {c: v for c, v in zip(columns, row, strict=False) if c}
        if not (cells.get("code") or cells.get("description")):
            continue
        color, size = cells.get("color", ""), cells.get("size", "")
        if cells.get("both"):
            color, _, size = (part.strip() for part in cells["both"].partition("/"))
        price = number(cells.get("price", ""))
        base = {
            "code": cells.get("code", ""),
            "description": cells.get("description", ""),
            "color": color,
            "size": normalize_size(size),
            "unit_price": str(price) if price is not None else None,
            "imprint": cells.get("imprint", ""),
        }
        breakdown = [(c[5:], number(v)) for c, v in cells.items() if c.startswith("size:") and v]
        if breakdown:
            lines += [{**base, "size": s, "quantity": str(q)} for s, q in breakdown if q]
        else:
            quantity = number(cells.get("quantity", ""))
            lines.append({**base, "quantity": str(quantity) if quantity is not None else None})
    return lines


def _ship_to(text: str) -> str:
    """The text after "Ship to", up to a blank line, a new label or the item table."""
    match = re.search(r"(?im)^\s*ship(?:ping)?(?: address| to)\s*:?[ \t]*(.*(?:\n.*){0,6})", text)
    if not match:
        return ""
    kept: list[str] = []
    for line in match.group(1).splitlines():
        cells = [_column(c) for c in re.split(r"\s{2,}|\||\t", line.strip())]
        if (kept and not line.strip()) or re.match(r"\s*[\w .#-]{2,30}:", line) or sum(map(bool, cells)) > 1:
            break
        if line.strip():
            kept.append(" ".join(line.split()))
    return ", ".join(kept)[:400]


def interpret(extraction: dict) -> dict:
    text = _tidy(extraction["text"])
    fields: dict = {}
    for name, pattern in _LABELS.items():
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        fields[name] = re.split(r"\s{3,}", match.group(1).strip())[0][:200].strip() if match else None
    if fields["po_number"] and not re.search(r"\d", fields["po_number"]):
        fields["po_number"] = None
    delivery = read_date(fields["requested_delivery"]) if fields["requested_delivery"] else None
    fields["requested_delivery"] = delivery
    candidates = [_lines_from(t) for t in extraction["tables"]] or []
    lines = max(candidates, key=len, default=[]) or _lines_from(_text_table(text))
    imprints = re.findall(r"(?im)^\s*(?:imprint|decoration)[^:\n]{0,20}:\s*(\S.*)", text)
    fields["imprints"] = list(dict.fromkeys(" ".join(i.split())[:300] for i in imprints))
    fields["ship_to"] = _ship_to(text)
    fields["lines"] = lines[:500]
    return fields


def as_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None

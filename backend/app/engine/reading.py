"""Finds the order's fields, and keeps only what the document really says.

With a language model connected, it reads the text first. Every value it returns must be in the
document. One that isn't is removed, which sends the order to a person. Without a model, or when it
can't answer, the fixed rules in interpretation.py read the document.
"""

import re
from decimal import Decimal

from ..integrations.language_model import language_model
from ..models import OrderLine
from .interpretation import interpret, normalize_size, number, read_date
from .issues import Issue

CENTS = Decimal("0.05")


def _source(extraction: dict) -> str:
    """The text, plus tables where the text alone doesn't show which cells belong together."""
    tables = "\n\n".join("\n".join(" | ".join(row) for row in table) for table in extraction["tables"])
    return f"{extraction['text']}\n\nTables in the document:\n{tables}" if tables else extraction["text"]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _numbers(text: str) -> set[Decimal]:
    return {n for w in re.findall(r"\d[\d,]*(?:\.\d+)?|\.\d+", text) if (n := number(w)) is not None}


class _Document:
    def __init__(self, text: str):
        self.plain = _plain(text)
        self.words = {_plain(w) for w in re.split(r"[\s|,;:/()]+", text)}
        self.numbers = _numbers(text)
        self.rows = [(_plain(row), _numbers(row)) for row in text.splitlines()]

    def text(self, value: str | None, limit: int) -> str:
        """The value if the document contains it, otherwise nothing."""
        value = " ".join((value or "").split())
        plain = _plain(value)
        # A short value such as "M" must be a word of its own, not part of another.
        found = plain in self.words if len(plain) < 4 else plain in self.plain
        return value[:limit] if plain and found else ""

    def parts(self, value: str | None, limit: int) -> str:
        """An address may be spread over lines or columns, so each part is checked."""
        parts = [p.strip() for p in re.split(r"[,\n]", value or "") if p.strip()]
        return ", ".join(parts)[:limit] if parts and all(self.text(p, 400) for p in parts) else ""

    def same_row(self, name: str | None, quantity: str | None) -> bool:
        """Whether one row of the document has both the item and its quantity."""
        plain, amount = _plain(name or ""), number(quantity or "")
        return any(plain in row and amount in numbers for row, numbers in self.rows)

    def number(self, value: str | None) -> str | None:
        n = number(value or "")
        return str(n) if n is not None and n in self.numbers else None


def grounded(answer: dict, source: str) -> dict:
    d = _Document(source)
    lines: list[dict] = []
    for x in answer["lines"][:500]:
        lines.append(
            {
                "code": d.text(x["code"], 120),
                "description": d.text(x["description"], 500),
                "color": d.text(x["color"], 120),
                "size": normalize_size(d.text(x["size"], 60)),
                "quantity": d.number(x["quantity"]),
                "unit_price": d.number(x["unit_price"]),
                "line_total": d.number(x["line_total"]),
                "imprint": d.text(x["imprint"], 500),
            }
        )
        lines[-1]["same_row"] = d.same_row(lines[-1]["code"] or lines[-1]["description"], lines[-1]["quantity"])
    po_number = d.text(answer["po_number"], 80)
    return {
        "method": "azure-openai",
        "po_number": po_number if re.search(r"\d", po_number) else None,
        "customer_name": d.text(answer["customer_name"], 200) or None,
        "account_number": d.text(answer["account_number"], 40) or None,
        "requested_delivery": read_date(d.text(answer["requested_delivery"], 40)),
        "ship_to": d.parts(answer["ship_to"], 400),
        "subtotal": d.number(answer["subtotal"]),
        "imprints": list(dict.fromkeys(t for i in answer["imprints"] if (t := d.text(i, 300)))),
        "lines": lines,
    }


def read_fields(extraction: dict) -> dict:
    if model := language_model():
        source = _source(extraction)
        if (answer := model.read(source)) is not None:
            return grounded(answer, source)
    return {**interpret(extraction), "method": "rules"}


def doubts(extraction: dict, po: dict, po_number: str | None, lines: list[OrderLine]) -> list[Issue]:
    """Values worth a second look: hard to read on a scan, or not adding up.

    A wrong quantity, or a misread code that happens to exist, wouldn't be caught in any other way.
    Everything goes into one question.
    """
    unclear = {_plain(w) for w in extraction.get("uncertain") or []} - {""}
    amounts = {number(w) for w in extraction.get("uncertain") or [] if re.search(r"\d", w)}
    read = dict(enumerate(po.get("lines") or [], start=1))
    found: list[str] = []
    check: list[dict] = []  # which lines, and what about them
    if po_number and unclear & {_plain(p) for p in [po_number, *po_number.split()]}:
        found.append(f"The PO number “{po_number}” is hard to read.")
        check.append({"code": "po_number", "label": "", "detail": ""})
    total, complete = Decimal(0), bool(lines)
    for line in lines:
        n, original = line.line_no, read.get(line.line_no, {})
        hard = [
            v for v in (line.raw_code, line.raw_color, line.raw_size) if v and unclear & set(map(_plain, v.split()))
        ]
        if hard:
            found.append(f"Line {n}: “{hard[0]}” is hard to read.")
            check.append({"code": str(n), "label": "item", "detail": line.raw_code or line.raw_description})
        if line.quantity is None or line.po_unit_price is None:
            complete = False
        else:
            total += line.quantity * line.po_unit_price
        if line.quantity is None:
            continue
        problem, printed = "", original.get("line_total")
        if line.quantity in amounts:
            problem = f"the quantity {line.quantity.normalize():f} is hard to read"
        elif printed and line.po_unit_price is not None:
            if abs(line.quantity * line.po_unit_price - Decimal(printed)) > CENTS:
                sum_ = f"{line.quantity.normalize():f} × ${line.po_unit_price:,.2f}"
                problem = f"{sum_} isn’t the printed total of ${Decimal(printed):,.2f}"
        elif original.get("same_row") is False:
            problem = f"the quantity {line.quantity.normalize():f} isn’t next to its item on the document"
        if problem:
            found.append(f"Line {n}: {problem}.")
            check.append({"code": str(n), "label": "quantity", "detail": line.raw_description or line.raw_code})
    subtotal = po.get("subtotal")
    if complete and subtotal and abs(total - Decimal(subtotal)) > CENTS:
        found.append(f"The lines add up to ${total:,.2f}, but the subtotal is ${Decimal(subtotal):,.2f}.")
    if not found:
        return []
    return [Issue("check", " ".join(["Compare these with the document.", *found])[:500], choices=check)]

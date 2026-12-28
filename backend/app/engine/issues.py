"""Questions the system can't answer safely by itself."""

from dataclasses import dataclass, field


@dataclass
class Issue:
    kind: str
    message: str
    line_no: int | None = None
    choices: list[dict] = field(default_factory=list)  # {"code", "label", "detail"}


KINDS = {
    "document": "Document can’t be read",
    "po_number": "PO number missing",
    "lines": "No order lines found",
    "customer": "Customer not identified",
    "item": "Item not identified",
    "variant": "Color or size not matched",
    "quantity": "Quantity missing",
    "shipping": "Shipping address missing",
    "customization": "Conflicting imprint instructions",
    "price": "Price difference",
    "vendor": "Vendor needs a decision",
    "duplicate": "Possible duplicate",
    "check": "Reading needs checking",
    "so_check": "Sales Order needs checking",
    "rejected": "Refused by Business Central",
}

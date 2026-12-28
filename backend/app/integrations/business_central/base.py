"""The only door to Business Central.

These are the application's own terms. Each adapter maps them to its own records.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Protocol


class TemporaryBCError(Exception):
    """Timeout, throttling or server fault. Safe to try again after looking up our reference."""

    def __init__(self, message: str = "", *, uncertain: bool = True):
        super().__init__(message)
        self.uncertain = uncertain  # an order may have been created all the same


class RejectedByBC(Exception):
    """Business Central refused the data. Trying again won't help."""


@dataclass(frozen=True)
class Customer:
    number: str
    name: str
    email: str = ""


@dataclass(frozen=True)
class Item:
    number: str
    description: str
    vendor: str
    vendor_item_no: str = ""


@dataclass(frozen=True)
class Variant:
    code: str
    description: str


@dataclass(frozen=True)
class NewOrderLine:
    item_no: str
    variant_code: str
    quantity: Decimal
    unit_price: Decimal
    imprint: str = ""


@dataclass(frozen=True)
class NewOrder:
    reference: str  # our own unique reference; stops a second order being created
    customer_no: str
    external_document_no: str
    ship_to: dict
    submitted_by: str
    requested_delivery: date | None = None
    lines: list[NewOrderLine] = field(default_factory=list)


@dataclass(frozen=True)
class OrderedLine:
    item_no: str
    variant_code: str
    quantity: Decimal
    unit_price: Decimal


@dataclass(frozen=True)
class SalesOrder:
    number: str
    reference: str
    customer_no: str
    external_document_no: str
    released: bool
    total: Decimal
    url: str | None = None
    lines: tuple[OrderedLine, ...] = ()


def normal_po(value: str) -> str:
    """ "PO-1234", "po 1234" and "1234" are the same PO number."""
    code = re.sub(r"[^A-Z0-9]", "", value.upper())
    return re.sub(r"^PO(?=\d)", "", code)[:80]


def closeness(a: str, b: str) -> float:
    """Orders the choices shown to a person. Never used to pick one."""
    a, b = a.lower(), b.lower()
    words = set(re.findall(r"[a-z0-9]+", a)) & set(re.findall(r"[a-z0-9]+", b))
    return SequenceMatcher(None, a, b).ratio() + 0.25 * len(words) + (0.5 if a in b else 0)


class BusinessCentral(Protocol):
    def customers_by_email(self, email: str) -> list[Customer]: ...
    def customer(self, number: str) -> Customer | None: ...
    def search_customers(self, text: str, limit: int = 10) -> list[Customer]: ...
    def item(self, number: str) -> Item | None: ...
    def items_by_vendor_code(self, code: str) -> list[Item]: ...
    def search_items(self, text: str, limit: int = 10) -> list[Item]: ...
    def variants(self, item_no: str) -> list[Variant]: ...
    def unit_price(self, item_no: str, customer_no: str, quantity: Decimal) -> Decimal: ...
    def orders_with_po(self, customer_no: str, po_number_normalized: str) -> list[SalesOrder]: ...
    def accepts_address(self, text: str) -> bool: ...
    def settle_seconds(self) -> int:
        """How long after a lost connection an order may still appear."""
        ...

    def find_order(self, reference: str, customer_no: str, external_document_no: str) -> SalesOrder | None: ...
    def create_order(self, order: NewOrder) -> None:
        """Create the order and leave it unreleased. The caller reads it back with find_order()."""
        ...

    def check(self) -> None:
        """Confirm the connection without changing anything."""
        ...

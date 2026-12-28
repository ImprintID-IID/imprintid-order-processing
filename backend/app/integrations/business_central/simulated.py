"""A stand-in for Business Central with made-up records, stored in the bc_simulator schema.

It keeps the promises the real integration must keep: a reference is used once, an order is
created whole or not at all, and new orders are not released.
"""

import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ...core.config import get_settings
from ...core.db import transaction
from ...models import SimCustomer, SimItem, SimSalesOrder
from .base import Customer, Item, NewOrder, OrderedLine, RejectedByBC, SalesOrder, Variant, closeness, normal_po

# Made-up records live outside the application, and are left out of its container image.
SAMPLE_DATA = Path(__file__).parents[3] / "sample_data" / "business-central.json"


def seed(db: Session) -> None:
    records = json.loads(SAMPLE_DATA.read_text("utf-8"))
    for row in records["customers"]:
        db.execute(insert(SimCustomer).values(row).on_conflict_do_nothing())
    for row in records["items"]:
        db.execute(insert(SimItem).values(row | {"unit_price": Decimal(row["unit_price"])}).on_conflict_do_nothing())


def refuse_sample_data() -> None:
    """Production must start with its own, empty database, never with one used for trying things out."""
    if get_settings().environment != "production":
        return
    with transaction() as db:
        if db.scalar(select(exists().select_from(SimCustomer))) or db.scalar(
            select(exists().select_from(SimSalesOrder))
        ):
            raise RuntimeError("This database holds sample data. Use a new, empty database for production.")


def _item(row: SimItem) -> Item:
    return Item(row.number, row.description, row.vendor, row.vendor_item_no)


def _order(row: SimSalesOrder) -> SalesOrder:
    return SalesOrder(
        number=f"DEMO-SO{row.id:06d}",
        reference=row.reference,
        customer_no=row.customer_no,
        external_document_no=row.external_document_no,
        released=row.released,
        total=row.total,
        lines=tuple(
            OrderedLine(x["item_no"], x["variant_code"], Decimal(x["quantity"]), Decimal(x["unit_price"]))
            for x in row.payload["lines"]
        ),
    )


class SimulatedBusinessCentral:
    def customers_by_email(self, email: str) -> list[Customer]:
        with transaction() as db:
            rows = db.scalars(select(SimCustomer).where(func.lower(SimCustomer.email) == email.strip().lower()))
            return [Customer(r.number, r.name, r.email) for r in rows]

    def customer(self, number: str) -> Customer | None:
        with transaction() as db:
            r = db.get(SimCustomer, number)
            return Customer(r.number, r.name, r.email) if r else None

    def search_customers(self, text: str, limit: int = 10) -> list[Customer]:
        with transaction() as db:
            rows = db.scalars(select(SimCustomer)).all()
        ranked = sorted(rows, key=lambda r: -closeness(text, f"{r.name} {r.number}"))
        return [Customer(r.number, r.name, r.email) for r in ranked[:limit]]

    def item(self, number: str) -> Item | None:
        with transaction() as db:
            row = db.get(SimItem, number)
            return _item(row) if row else None

    def items_by_vendor_code(self, code: str) -> list[Item]:
        with transaction() as db:
            rows = db.scalars(select(SimItem).where(func.lower(SimItem.vendor_item_no) == code.strip().lower()))
            return [_item(r) for r in rows]

    def search_items(self, text: str, limit: int = 10) -> list[Item]:
        with transaction() as db:
            rows = db.scalars(select(SimItem)).all()
        ranked = sorted(rows, key=lambda r: -closeness(text, f"{r.description} {r.number}"))
        return [_item(r) for r in ranked[:limit]]

    def variants(self, item_no: str) -> list[Variant]:
        with transaction() as db:
            row = db.get(SimItem, item_no)
            return [Variant(v["code"], v["description"]) for v in row.variants] if row else []

    def unit_price(self, item_no: str, customer_no: str, quantity: Decimal) -> Decimal:
        with transaction() as db:
            row = db.get(SimItem, item_no)
        if row is None:
            raise RejectedByBC(f"Item {item_no} doesn’t exist.")
        return Decimal(row.unit_price)

    def orders_with_po(self, customer_no: str, po_number_normalized: str) -> list[SalesOrder]:
        with transaction() as db:
            rows = db.scalars(select(SimSalesOrder).where(SimSalesOrder.customer_no == customer_no)).all()
        return [_order(r) for r in rows if normal_po(r.external_document_no) == po_number_normalized]

    def accepts_address(self, text: str) -> bool:
        return True

    def settle_seconds(self) -> int:
        return 0

    def check(self) -> None:
        self.customer("")

    def find_order(self, reference: str, customer_no: str, external_document_no: str) -> SalesOrder | None:
        with transaction() as db:
            row = db.scalar(select(SimSalesOrder).where(SimSalesOrder.reference == reference))
            return _order(row) if row else None

    def create_order(self, order: NewOrder) -> None:
        if self.customer(order.customer_no) is None:
            raise RejectedByBC(f"Customer {order.customer_no} doesn’t exist.")
        if not order.lines:
            raise RejectedByBC("The order has no lines.")
        for line in order.lines:
            if line.variant_code not in {v.code for v in self.variants(line.item_no)}:
                raise RejectedByBC(f"Variant {line.variant_code} isn’t valid for item {line.item_no}.")
        with transaction() as db:
            db.execute(
                insert(SimSalesOrder)
                .values(
                    reference=order.reference,
                    customer_no=order.customer_no,
                    external_document_no=order.external_document_no,
                    released=False,
                    total=sum((x.quantity * x.unit_price for x in order.lines), Decimal(0)),
                    payload={
                        "ship_to": order.ship_to,
                        "submitted_by": order.submitted_by,
                        "lines": [
                            {
                                "item_no": x.item_no, "variant_code": x.variant_code, "imprint": x.imprint,
                                "quantity": str(x.quantity), "unit_price": str(x.unit_price),
                            }
                            for x in order.lines
                        ],
                    },
                )
                .on_conflict_do_nothing(index_elements=[SimSalesOrder.reference])
            )  # fmt: skip

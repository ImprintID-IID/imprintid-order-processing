"""Matches a purchase order to Business Central and collects what needs a person.

Only certain matches are accepted: an exact code, an approved mapping or an employee's choice.
Similar names are offered as choices, never picked. Every code is checked in Business Central
each time, including codes from mappings and employees.
"""

import hashlib
import re
from decimal import Decimal
from difflib import SequenceMatcher

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..integrations.business_central.base import BusinessCentral, Customer, Item, Variant, normal_po
from ..models import CodeMapping, Document, Order, OrderLine
from ..services import app_settings
from .issues import Issue
from .reading import doubts
from .states import S
from .vendors import WORKFLOWS


def normal(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _mapping(db: Session, kind: str, customer_no: str, value: str, item_no: str = "") -> str | None:
    """The customer's own mapping wins over one that applies to everyone."""
    if not value:
        return None
    return db.scalar(
        select(CodeMapping.target_code)
        .where(
            CodeMapping.kind == kind,
            CodeMapping.status == "approved",
            CodeMapping.customer_no.in_({customer_no, ""}),
            CodeMapping.item_no == item_no,
            CodeMapping.source_value == value,
        )
        .order_by(CodeMapping.customer_no.desc())
        .limit(1)
    )


def _customer_choice(c: Customer, why: str) -> dict:
    return {"code": c.number, "label": c.name, "detail": f"{c.number}, {why}"}


def _match_customer(db: Session, bc: BusinessCentral, order: Order) -> list[Issue]:
    po = order.interpretation or {}
    if order.decisions.get("customer") and order.customer_no:
        chosen = bc.customer(order.customer_no)
        if chosen:
            order.customer_name = chosen.name
            return []
    order.customer_no = order.customer_name = None
    email = order.customer_email.lower()
    found: dict[str, tuple[Customer, str]] = {}
    mapped = _mapping(db, "customer_email", "", email)
    if mapped and (c := bc.customer(mapped)):
        found[c.number] = (c, "approved for this email")
    else:
        found |= {c.number: (c, "same email address") for c in bc.customers_by_email(email)}
    if (account := po.get("account_number")) and (c := bc.customer(account)):
        found.setdefault(c.number, (c, "account number on the PO"))
    if len(found) == 1:
        customer, _ = next(iter(found.values()))
        order.customer_no, order.customer_name = customer.number, customer.name
        return []
    choices = [_customer_choice(c, why) for c, why in found.values()]
    if name := po.get("customer_name"):
        choices += [_customer_choice(c, "similar name") for c in bc.search_customers(name, 3) if c.number not in found]
    message = (
        "More than one customer matches this PO." if found else f"No customer uses the email {order.customer_email}."
    )
    return [Issue("customer", message, choices=choices)]


def _match_item(db: Session, bc: BusinessCentral, order: Order, line: OrderLine) -> tuple[Item | None, Issue | None]:
    if line.item_source == "employee" and line.item_no and (item := bc.item(line.item_no)):
        return item, None
    line.item_no = line.item_description = line.item_source = None
    code = line.raw_code.strip()
    key = normal(code or line.raw_description)
    if (target := _mapping(db, "item", order.customer_no or "", key)) and (item := bc.item(target)):
        line.item_source = "mapping"
        return item, None
    if code:
        if item := bc.item(code) or bc.item(code.upper()):
            line.item_source = "exact"
            return item, None
        same_code = bc.items_by_vendor_code(code)
        if len(same_code) == 1:
            line.item_source = "exact"
            return same_code[0], None
    wanted = f"{line.raw_description} {code}".strip()
    choices = [
        {"code": i.number, "label": i.description, "detail": ", ".join(filter(None, (i.number, i.vendor)))}
        for i in bc.search_items(line.raw_description or code, 5)
    ]
    return None, Issue("item", f"Line {line.line_no}: no item matches “{wanted}”.", line.line_no, choices)


def _match_variant(
    db: Session, bc: BusinessCentral, order: Order, line: OrderLine, item_no: str
) -> tuple[bool, Issue | None]:
    options = bc.variants(item_no)
    if not options:
        line.variant_code, line.variant_source = "", "exact"
        return True, None
    codes = {v.code for v in options}
    if line.variant_source == "employee" and line.variant_code in codes:
        return True, None
    line.variant_code = line.variant_source = None
    raw = f"{line.raw_color} {line.raw_size}".strip()
    wanted = normal(raw)
    target = _mapping(db, "variant", order.customer_no or "", wanted, item_no)
    if target in codes:
        line.variant_code, line.variant_source = target, "mapping"
        return True, None
    exact = [v for v in options if wanted and wanted in (normal(v.description), normal(v.code))]
    if len(exact) == 1:
        line.variant_code, line.variant_source = exact[0].code, "exact"
        return True, None

    def closeness(v: Variant) -> float:
        same_size = normal(v.description).endswith(normal(line.raw_size)) if line.raw_size else 0
        return SequenceMatcher(None, wanted, normal(v.description)).ratio() + same_size

    ranked = sorted(options, key=closeness, reverse=True)
    choices = [{"code": v.code, "label": v.description, "detail": v.code} for v in ranked]
    text_ = f"Line {line.line_no}: “{raw}” isn’t a color or size of item {item_no}." if raw else (
        f"Line {line.line_no}: the PO doesn’t give a color or size for item {item_no}."
    )  # fmt: skip
    return False, Issue("variant", text_, line.line_no, choices)


def _check_price(bc: BusinessCentral, order: Order, line: OrderLine, tolerance: Decimal) -> Issue | None:
    assert line.item_no and line.quantity
    price = bc.unit_price(line.item_no, order.customer_no or "", line.quantity)
    line.bc_unit_price = price
    asked = line.po_unit_price
    if asked is None or line.price_choice or abs(asked - price) <= abs(price) * tolerance / 100:
        return None
    return Issue(
        "price",
        f"Line {line.line_no}: the PO says ${asked:,.2f} and Business Central says ${price:,.2f}.",
        line.line_no,
        [
            {"code": "bc", "label": f"Business Central price, ${price:,.2f}", "detail": "Current price"},
            {"code": "po", "label": f"PO price, ${asked:,.2f}", "detail": "A reason is required"},
        ],
    )


def _check_vendor(order: Order, items: list[Item]) -> list[Issue]:
    vendors = sorted({i.vendor for i in items if i.vendor})
    if not vendors:
        return []
    order.vendor = vendors[0] if len(vendors) == 1 else "Mixed"
    if order.decisions.get("vendor"):
        return []
    if len(vendors) > 1:
        # Pending business decision: one Sales Order or one per vendor.
        return [Issue("vendor", f"This PO has items from more than one vendor: {', '.join(vendors)}.")]
    if order.vendor_requested and order.vendor_requested != vendors[0]:
        return [Issue("vendor", f"{order.vendor_requested} was selected, but the items belong to {vendors[0]}.")]
    return []


def _find_duplicates(db: Session, bc: BusinessCentral, order: Order) -> list[Issue]:
    if order.decisions.get("not_duplicate"):
        return []
    taken = Order.status.in_([S.CREATING_SO, S.COMPLETED])
    earlier = Order.status.not_in([S.CANCELLED, S.DUPLICATE, S.FAILED]) & (Order.reference < order.reference)
    others = select(Order).where(Order.id != order.id, taken | earlier)
    same_file = db.scalar(
        others.join(Document, Document.id == Order.document_id).where(Document.sha256 == order.document.sha256).limit(1)
    )
    same_po = None
    if order.customer_no and order.po_number_normalized:
        same_po = db.scalar(
            others.where(
                Order.customer_no == order.customer_no,
                Order.po_number_normalized == order.po_number_normalized,
            ).limit(1)
        )
    if match := same_po or same_file:
        what = "customer and PO number" if same_po else "file"
        known = match.so_number or match.reference
        return [Issue("duplicate", f"Another submission has the same {what}: {known}.")]
    if order.customer_no and order.po_number_normalized:
        existing = [
            o
            for o in bc.orders_with_po(order.customer_no, order.po_number_normalized)
            if o.reference != order.reference
        ]
        if existing:
            return [Issue("duplicate", f"Business Central already has this PO as {existing[0].number}.")]
    return []


def validate(db: Session, bc: BusinessCentral, order: Order) -> list[Issue]:
    issues: list[Issue] = []
    po = order.interpretation or {}
    order.po_number_normalized = normal_po(order.po_number) if order.po_number else None
    if not order.po_number_normalized:
        issues.append(Issue("po_number", "No PO number was found on the document."))
    issues += _match_customer(db, bc, order)

    # Held until this transaction ends, so two copies of one PO can't both pass the check.
    key = f"{order.customer_no}|{order.po_number_normalized}|"
    number = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    db.execute(text("select pg_advisory_xact_lock(:n)"), {"n": number})
    db.flush()
    issues += _find_duplicates(db, bc, order)

    if not order.lines:
        issues.append(Issue("lines", "No order lines were found. Add them from the document."))
    tolerance = Decimal(str(app_settings.get(db, "price_tolerance_percent")))
    items: list[Item] = []
    for line in order.lines:
        if line.quantity is None or line.quantity <= 0:
            issues.append(Issue("quantity", f"Line {line.line_no}: the quantity is missing.", line.line_no))
        item, problem = _match_item(db, bc, order, line)
        if problem:
            issues.append(problem)
        if item is None:
            continue
        items.append(item)
        line.item_no, line.item_description = item.number, item.description
        ok, problem = _match_variant(db, bc, order, line, item.number)
        if problem:
            issues.append(problem)
        if ok and line.quantity and line.quantity > 0 and (problem := _check_price(bc, order, line, tolerance)):
            issues.append(problem)
    issues += _check_vendor(order, items)
    if (workflow := WORKFLOWS.get(order.vendor or "")) and len(items) == len(order.lines):
        issues += workflow.check(order.lines)
    address = (order.ship_to or {}).get("text")
    if not address:
        issues.append(Issue("shipping", "No shipping address was found on the document."))
    elif not bc.accepts_address(address):
        text_ = f"The address “{address[:300]}” needs a street, city, state and ZIP code, separated by commas."
        issues.append(Issue("shipping", text_))
    if not order.decisions.get("reading_checked"):
        issues += doubts(order.extraction or {}, po, order.po_number, order.lines)
    imprints = po.get("imprints") or []
    if len(imprints) > 1 and not order.decisions.get("imprint"):
        choices = [{"code": i, "label": i, "detail": "Written on the PO"} for i in imprints]
        issues.append(Issue("customization", "The PO gives more than one imprint instruction.", choices=choices))
    db.flush()
    return issues

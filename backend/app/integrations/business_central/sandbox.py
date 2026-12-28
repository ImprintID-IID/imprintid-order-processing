"""Business Central online, Sandbox environments only, through the standard API v2.0.

Fields: https://learn.microsoft.com/dynamics365/business-central/dev-itpro/api-reference/v2.0/
It uses only documented standard fields. The company's custom API can add what the standard one lacks:
vendor item numbers, customer prices and imprint fields.

Our reference is the first line of each order, a comment. That is how an order is found again after a
lost connection.
"""

import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from ...core.config import get_settings
from .. import entra, http
from .address import split_address
from .base import (
    Customer,
    Item,
    NewOrder,
    OrderedLine,
    RejectedByBC,
    SalesOrder,
    TemporaryBCError,
    Variant,
    closeness,
    normal_po,
)

NAME = "Business Central"
ROOT = "https://api.businesscentral.dynamics.com"
MARK = "Order Intake"
TEXT_LIMIT, PO_LIMIT = 100, 35
CACHE_SECONDS = 60
DUPLICATE_SEARCH_DAYS = 730


def _text(value: str) -> str:
    """A value inside an OData filter. Values come from customer documents, so quotes are escaped."""
    return "'" + re.sub(r"[\x00-\x1f]", " ", value).replace("'", "''") + "'"


class SandboxBusinessCentral:
    def __init__(self) -> None:
        s = get_settings()
        self.tenant, self.environment, self.company = s.entra_tenant_id, s.bc_environment, s.bc_company
        self.vendors = {k.upper(): v for k, v in s.bc_vendor_by_category.items()}
        self._company_id = ""
        self._setup = threading.Lock()
        self._cache: dict[tuple, tuple[float, Any]] = {}

    # ---- Requests ----
    def _send(self, method: str, url: str, *, timeout: float = 30, **options: Any) -> dict:
        try:
            headers = {"Authorization": f"Bearer {entra.token(entra.BUSINESS_CENTRAL)}"}
            return http.send(NAME, method, url, headers=headers, timeout=timeout, **options).json()
        except http.ServiceDown as exc:
            # Only a request to create can have created something. A failed lookup is safe to repeat soon.
            raise TemporaryBCError(str(exc), uncertain=exc.uncertain and method != "GET") from exc
        except ValueError as exc:
            raise TemporaryBCError("Unexpected answer", uncertain=method != "GET") from exc

    def _base(self) -> str:
        """The company's address, after making sure that this isn't a production environment."""
        root = f"{ROOT}/v2.0/{quote(self.tenant)}/{quote(self.environment)}/api/v2.0"
        with self._setup:
            if not self._company_id:
                self._require_sandbox()
                try:
                    companies = self._send("GET", f"{root}/companies")["value"]
                except http.ServiceRefused as exc:
                    raise TemporaryBCError(
                        "Business Central refused the application. Check its access.", uncertain=False
                    ) from exc
                match = [c["id"] for c in companies if self.company in (c["name"], c["id"])]
                if not match:
                    raise TemporaryBCError(f"The company “{self.company}” isn’t in this environment.", uncertain=False)
                self._company_id = match[0]
        return f"{root}/companies({self._company_id})"

    def _require_sandbox(self) -> None:
        try:
            known = self._send("GET", f"{ROOT}/environments/v1.2")["value"]
        except http.ServiceRefused:
            known = []  # this application may not list environments, so the name has to be clear
        kind = next((e["type"] for e in known if e["name"].lower() == self.environment.lower()), None)
        if kind.lower() != "sandbox" if kind else "sandbox" not in self.environment.lower():
            raise TemporaryBCError(
                f"“{self.environment}” isn’t confirmed as a Sandbox, so it isn’t used.", uncertain=False
            )

    def _list(self, entity: str, where: str, *, limit: int | None = None, **options: str) -> list[dict]:
        params: dict[str, str] = {"$filter": where, **{f"${k}": v for k, v in options.items()}}
        if limit:
            params["$top"] = str(limit)
        try:
            page = self._send("GET", f"{self._base()}/{entity}", params=params)
            rows = page["value"]
            while (more := page.get("@odata.nextLink")) and not limit:
                if not more.startswith(ROOT + "/"):
                    raise TemporaryBCError("Unexpected answer")
                page = self._send("GET", more)
                rows += page["value"]
        except http.ServiceRefused as exc:
            raise TemporaryBCError("Business Central refused a search. Check the application’s access.") from exc
        return rows

    def _cached(self, key: tuple, load: Callable[[], Any]) -> Any:
        until, value = self._cache.get(key, (0.0, None))
        if time.monotonic() > until:
            value = load()
            if len(self._cache) > 2000:
                self._cache.clear()
            self._cache[key] = (time.monotonic() + CACHE_SECONDS, value)
        return value

    def check(self) -> None:
        self._list("customers", "number ne ''", limit=1, select="number")

    # ---- Customers and items ----
    @staticmethod
    def _customer(row: dict) -> Customer:
        return Customer(row["number"], row["displayName"], row.get("email") or "")

    def customers_by_email(self, email: str) -> list[Customer]:
        spellings = dict.fromkeys([email.strip(), email.strip().lower()])
        where = " or ".join(f"email eq {_text(e)}" for e in spellings)
        return [self._customer(r) for r in self._list("customers", where, select="number,displayName,email")]

    def customer(self, number: str) -> Customer | None:
        rows = self._list("customers", f"number eq {_text(number)}", limit=1, select="number,displayName,email")
        return self._customer(rows[0]) if rows else None

    def _search(self, entity: str, text: str, extra: str = "") -> list[dict]:
        """Records with one of the longest words in their name. Upper and lower case may matter."""
        words = sorted(set(re.findall(r"[^\W_]{3,}", text)), key=len, reverse=True)[:3]
        if not words:
            return []
        spellings = dict.fromkeys(s for w in words for s in (w, w.lower(), w.upper(), w.capitalize()))
        where = " or ".join(f"contains(displayName,{_text(s)})" for s in spellings)
        return self._list(entity, f"({where}){extra}", limit=200)

    def search_customers(self, text: str, limit: int = 10) -> list[Customer]:
        exact = self.customer(text.strip()) if len(text.strip()) <= 20 else None
        found = [self._customer(r) for r in self._search("customers", text)]
        found.sort(key=lambda c: -closeness(text, f"{c.name} {c.number}"))
        return ([exact] if exact else []) + [c for c in found if c != exact][: limit - bool(exact)]

    def _item_row(self, number: str) -> dict | None:
        rows = self._cached(("item", number), lambda: self._list("items", f"number eq {_text(number)}", limit=1))
        return rows[0] if rows else None

    def _item(self, row: dict) -> Item:
        # The standard API has no vendor. The item category stands in for it, as set up by the company.
        vendor = self.vendors.get((row.get("itemCategoryCode") or "").upper(), "")
        return Item(row["number"], row["displayName"], vendor)

    def item(self, number: str) -> Item | None:
        row = self._item_row(number) if len(number) <= 20 else None
        return self._item(row) if row else None

    def items_by_vendor_code(self, code: str) -> list[Item]:
        return []  # not in the standard API, so an approved mapping or a person matches these codes

    def search_items(self, text: str, limit: int = 10) -> list[Item]:
        exact = self.item(text.strip())
        found = [self._item(r) for r in self._search("items", text, " and blocked eq false")]
        found.sort(key=lambda i: -closeness(text, f"{i.description} {i.number}"))
        return ([exact] if exact else []) + [i for i in found if i != exact][: limit - bool(exact)]

    def _variant_rows(self, item_no: str) -> list[dict]:
        return self._cached(
            ("variants", item_no), lambda: self._list("itemVariants", f"itemNumber eq {_text(item_no)}")
        )

    def variants(self, item_no: str) -> list[Variant]:
        return [Variant(v["code"], v.get("description") or v["code"]) for v in self._variant_rows(item_no)]

    def unit_price(self, item_no: str, customer_no: str, quantity: Decimal) -> Decimal:
        """The item's own price. The standard API doesn't show prices agreed with a customer."""
        row = self._item_row(item_no)
        if row is None:
            raise TemporaryBCError(f"Item {item_no} can’t be read.")
        return Decimal(str(row["unitPrice"]))

    # ---- Orders ----
    def accepts_address(self, text: str) -> bool:
        return split_address(text) is not None

    def settle_seconds(self) -> int:
        """Business Central may finish a request up to 8 minutes after the connection was lost."""
        return 540

    def _order(self, row: dict) -> SalesOrder:
        lines = row.get("salesOrderLines") or []
        notes = (re.match(rf"{MARK} (\S+)", x.get("description") or "") for x in lines if x["lineType"] == "Comment")
        ordered = []
        for x in lines:
            if x["lineType"] == "Item":
                item_no = x["lineObjectNumber"]
                variants = {v["id"]: v["code"] for v in self._variant_rows(item_no)}
                code = variants.get(x.get("itemVariantId"), "")
                ordered.append(OrderedLine(item_no, code, Decimal(str(x["quantity"])), Decimal(str(x["unitPrice"]))))
        where = f"'No.' IS '{row['number']}'"
        return SalesOrder(
            number=row["number"],
            reference=next((n[1] for n in notes if n), ""),
            customer_no=row["customerNumber"],
            external_document_no=row["externalDocumentNumber"],
            released=row["status"] != "Draft",  # the API calls an unreleased order "Draft"
            total=Decimal(str(row["totalAmountExcludingTax"])),
            url=f"https://businesscentral.dynamics.com/{quote(self.tenant)}/{quote(self.environment)}"
            f"?company={quote(self.company)}&page=42&filter={quote(where)}",
            lines=tuple(ordered),
        )

    def orders_with_po(self, customer_no: str, po_number_normalized: str) -> list[SalesOrder]:
        """Open orders, and invoices of orders that are already finished."""
        since = (datetime.now(UTC) - timedelta(days=DUPLICATE_SEARCH_DAYS)).date().isoformat()
        customer = f"customerNumber eq {_text(customer_no)}"
        # First only the numbers, because a customer can have many open orders.
        short = self._list("salesOrders", customer, select="number,externalDocumentNumber")
        same = {r["number"] for r in short if normal_po(r["externalDocumentNumber"]) == po_number_normalized}
        orders = [r for n in same for r in self._list("salesOrders", f"number eq {_text(n)}", expand="salesOrderLines")]
        found = [self._order(r) for r in orders]
        invoices = self._list(
            "salesInvoices",
            f"{customer} and invoiceDate ge {since}",
            select="number,externalDocumentNumber,customerNumber,totalAmountExcludingTax",
        )
        found += [
            SalesOrder(
                number=f"invoice {r['number']}",
                reference="",
                customer_no=customer_no,
                external_document_no=r["externalDocumentNumber"],
                released=True,
                total=Decimal(str(r["totalAmountExcludingTax"])),
            )
            for r in invoices
            if normal_po(r["externalDocumentNumber"]) == po_number_normalized
        ]
        return found

    def find_order(self, reference: str, customer_no: str, external_document_no: str) -> SalesOrder | None:
        # Business Central keeps this number in capitals.
        po_number = _text(external_document_no.upper())
        where = f"customerNumber eq {_text(customer_no)} and externalDocumentNumber eq {po_number}"
        same_po = self._list("salesOrders", where, expand="salesOrderLines")
        orders = [self._order(r) for r in same_po]
        # An order without any lines may be ours, cut off before the first line was saved.
        return next((o for o in orders if o.reference == reference), None) or next(
            (o for o, r in zip(orders, same_po, strict=True) if not r.get("salesOrderLines")), None
        )

    def create_order(self, order: NewOrder) -> None:
        address = split_address(order.ship_to.get("text", ""))
        if address is None:
            raise RejectedByBC("The shipping address needs a street, city, state and ZIP code.")
        if len(order.external_document_no) > PO_LIMIT:
            raise RejectedByBC(f"The PO number is longer than {PO_LIMIT} characters.")
        lines = _comments(f"{MARK} {order.reference} submitted by {order.submitted_by}")
        for line in order.lines:
            item = self._item_row(line.item_no)
            if item is None:
                raise RejectedByBC(f"Item {line.item_no} doesn’t exist.")
            new: dict[str, Any] = {"lineType": "Item", "lineObjectNumber": line.item_no}
            if line.variant_code:
                ids = {v["code"]: v["id"] for v in self._variant_rows(line.item_no)}
                if line.variant_code not in ids:
                    raise RejectedByBC(f"Variant {line.variant_code} isn’t valid for item {line.item_no}.")
                new["itemVariantId"] = ids[line.variant_code]
            # Prices are per base unit, so quantities must be too.
            new |= {"unitOfMeasureCode": item["baseUnitOfMeasureCode"], "quantity": float(line.quantity)}
            lines += [new | {"unitPrice": float(line.unit_price)}, *_comments(line.imprint)]
        body: dict[str, Any] = {
            "customerNumber": order.customer_no,
            "externalDocumentNumber": order.external_document_no,
            "shipToName": address["name"],
            "shipToContact": address["contact"],
            "shipToAddressLine1": address["street"],
            "shipToAddressLine2": address["street_2"],
            "shipToCity": address["city"],
            "shipToState": address["state"],
            "shipToPostCode": address["zip"],
            "requestedDeliveryDate": order.requested_delivery and order.requested_delivery.isoformat(),
        }
        body = {k: v for k, v in body.items() if v} | {"salesOrderLines": lines}
        try:
            self._send("POST", f"{self._base()}/salesOrders", json=body, timeout=150)
        except http.ServiceRefused as exc:
            if exc.status in (401, 403, 404):
                raise TemporaryBCError(
                    "Business Central refused the application. Check its access.", uncertain=False
                ) from exc
            raise RejectedByBC(str(exc)) from exc


def _comments(text: str) -> list[dict]:
    text = " ".join(text.split())
    return [{"lineType": "Comment", "description": text[n : n + TEXT_LIMIT]} for n in range(0, len(text), TEXT_LIMIT)]

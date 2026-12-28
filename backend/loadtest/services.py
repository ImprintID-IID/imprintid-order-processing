"""Simulated Microsoft services with realistic delays, limits and faults. Listens on this computer only."""

import asyncio
import base64
import io
import json
import random
import re

from pypdf import PdfReader
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.engine.interpretation import interpret

# Seconds. Estimates, not measurements of the real services.
READ, CREATE, OCR_READY, AI = 0.25, 2.0, 5.0, 6.0
READ_FAULTS = 0.01  # answers "503, busy"
LOST_ANSWERS = 0.02  # the order is saved, but the answer never arrives
BC_AT_ONCE = 5  # Business Central's own limit per user
COLORS, SIZES = ("Navy", "Black", "White", "Red"), ("S", "M", "L", "XL")

ITEMS = [
    {"number": f"ITEM-{n}", "displayName": f"Sample Product {n}", "itemCategoryCode": ("TEES", "PENS")[n % 2],
     "unitPrice": 2 + n / 4, "baseUnitOfMeasureCode": "PCS", "blocked": False}
    for n in range(100)
]  # fmt: skip
VARIANTS = [
    {"id": f"{i['number']}/{c}-{s}", "itemNumber": i["number"], "code": f"{c[:3].upper()}-{s}", "description": f"{c} / {s}"}
    for i in ITEMS for c in COLORS for s in SIZES
]  # fmt: skip
CUSTOMERS = [
    {"number": f"C{n:03d}", "displayName": f"Sample Customer {n}", "email": f"orders{n}@customer.example"}
    for n in range(80)
]
orders: list[dict] = []
scans: dict[str, tuple[float, str]] = {}
stats = {"bc_calls": 0, "bc_busy": 0, "bc_peak": 0, "faults": 0, "lost_answers": 0, "ocr": 0, "ai": 0, "events": 0}
_running = 0


async def token(_: Request) -> Response:
    await asyncio.sleep(0.1)
    return JSONResponse({"access_token": "load-test", "expires_in": 3599})


async def ocr(r: Request) -> Response:
    if r.method == "POST":
        data = base64.b64decode((await r.json())["base64Source"])
        stats["ocr"] += 1
        key = str(len(scans))
        # The test puts the words of a scan in the file's metadata, because nothing here can read pictures.
        words = str((PdfReader(io.BytesIO(data)).metadata or {}).get("/Subject", ""))
        scans[key] = (asyncio.get_running_loop().time() + OCR_READY, words)
        await asyncio.sleep(0.3)
        return Response(status_code=202, headers={"operation-location": f"https://ocr.example/results/{key}"})
    ready, words = scans[r.path_params["key"]]
    if asyncio.get_running_loop().time() < ready:
        return JSONResponse({"status": "running"})
    result = {"content": words.replace("~", "\n"), "pages": [{"words": []}], "tables": []}
    return JSONResponse({"status": "succeeded", "analyzeResult": result})


async def ai(r: Request) -> Response:
    text = (await r.json())["messages"][1]["content"]
    stats["ai"] += 1
    await asyncio.sleep(random.uniform(AI / 2, AI * 1.5))
    po = interpret({"text": text, "tables": []})
    lines = [{"line_total": None, **line} for line in po["lines"]]
    fields = {**po, "subtotal": None, "lines": lines}
    message = {"content": json.dumps(fields, default=str), "refusal": None}
    return JSONResponse({"choices": [{"finish_reason": "stop", "message": message}]})


async def business_central(r: Request) -> Response:
    global _running
    stats["bc_calls"] += 1
    if _running >= BC_AT_ONCE:
        stats["bc_busy"] += 1
        return Response(status_code=429, headers={"retry-after": "2"})
    _running += 1
    stats["bc_peak"] = max(stats["bc_peak"], _running)
    try:
        return await _business_central(r)
    finally:
        _running -= 1


async def _business_central(r: Request) -> Response:
    entity = r.url.path.rsplit("/", 1)[-1]
    if r.method == "POST":
        body = await r.json()
        await asyncio.sleep(random.uniform(CREATE / 2, CREATE * 1.5))
        lines = [{"itemVariantId": None, **x} for x in body["salesOrderLines"]]
        total = sum(x["quantity"] * x["unitPrice"] for x in lines if x["lineType"] == "Item")
        number = f"LOAD-SO{len(orders) + 1:05d}"
        order = body | {"number": number, "status": "Draft", "salesOrderLines": lines, "totalAmountExcludingTax": total}
        orders.append(order)
        if random.random() < LOST_ANSWERS:
            stats["lost_answers"] += 1
            return Response(status_code=504)
        return JSONResponse(order, 201)
    await asyncio.sleep(random.uniform(READ / 2, READ * 1.5))
    if entity == "v1.2":
        return JSONResponse({"value": [{"name": "Load-Sandbox", "type": "Sandbox"}]})
    if entity == "companies":
        return JSONResponse({"value": [{"id": "c", "name": "Load"}]})
    if random.random() < READ_FAULTS:
        stats["faults"] += 1
        return Response(status_code=503)
    rows = {"customers": CUSTOMERS, "items": ITEMS, "itemVariants": VARIANTS, "salesOrders": orders}.get(entity, [])
    for field, value in re.findall(r"(\w+) eq '([^']*)'", r.query_params["$filter"]):
        rows = [x for x in rows if x[field] == value]
    top = r.query_params.get("$top")
    return JSONResponse({"value": rows[: int(top)] if top else rows})


async def flow(_: Request) -> Response:
    stats["events"] += 1
    return Response(status_code=202)


async def report(_: Request) -> Response:
    return JSONResponse({"stats": stats, "orders": orders})


# app.integrations.http sends every call here, with the real host name as the first part of the path.
app = Starlette(
    routes=[
        Route("/login.microsoftonline.com/{rest:path}", token, methods=["POST"]),
        Route("/ocr.example/results/{key}", ocr),
        Route("/ocr.example/{rest:path}", ocr, methods=["POST"]),
        Route("/ai.example/{rest:path}", ai, methods=["POST"]),
        Route("/api.businesscentral.dynamics.com/{rest:path}", business_central, methods=["GET", "POST"]),
        Route("/flow.example/{rest:path}", flow, methods=["POST"]),
        Route("/report", report),
    ]
)

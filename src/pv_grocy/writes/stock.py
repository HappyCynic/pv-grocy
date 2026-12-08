# SPDX-FileCopyrightText: 2026 Happy Cynic Software LLC
# SPDX-License-Identifier: Apache-2.0

"""Stock changes. Each one is a single Grocy booking with a transaction_id that stock_undo
reverts."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from pydantic import Field

from ..config import Access
from ..errors import ToolInputError
from ..resolve import Ref, names, resolve, resolve_id, resolve_optional
from ..tooling import (
    DESTROYS,
    NO_UNDO,
    WRITE_NOTE,
    Amount,
    Date,
    Id,
    Text,
    ToolGroup,
    flag,
    grocy,
    ref_field,
    require,
    writer,
)
from ..tools.stock import NEVER, TRANSACTION_ID

TOOLS = ToolGroup()

UNDO_HINT = "Each change returns a transaction_id; stock_undo reverts it."
TARE_NOTE = (
    "For a product with tare weight handling (stock_product shows it), Grocy expects the "
    "gross weight including the container."
)
DUE_DEFAULT_NOTE = (
    "Without `best_before_date`, Grocy books today plus the product's "
    "`default_best_before_days` (0 means today, -1 means never); stock_entry_update fixes "
    "the due date of stock already booked."
)
MERGE_NOTE = (
    "If an edit makes the entry identical to another entry of the same product (same due "
    "date, purchase date, price, opened state, location, store and note), Grocy merges the "
    "two into one entry (`merged_into` in the result, `undoable` false). "
    + NO_UNDO
    + " Other edits return a transaction_id that stock_undo reverts."
)

DueDate = Annotated[
    str,
    Field(
        pattern=r"^(\d{4}-\d{2}-\d{2}|never)$",
        description=f"YYYY-MM-DD, or `never` for Grocy's never-expires date {NEVER}",
    ),
]
# What PUT /stock/entry/{id} must carry: Grocy stores every field left out as null.
ENTRY_SENT = (
    "amount",
    "best_before_date",
    "purchased_date",
    "price",
    "location_id",
    "shopping_location_id",
    "note",
)
# Grocy merges entries of a product that are equal in all of these (its stock_splits view).
MERGE_KEYS = (
    "best_before_date",
    "purchased_date",
    "price",
    "opened_date",
    "location_id",
    "shopping_location_id",
    "note",
)


async def _after(pid: int) -> dict[str, Any]:
    d = await grocy().get(f"/stock/products/{pid}") or {}
    return {
        "amount": d.get("stock_amount"),
        "amount_opened": d.get("stock_amount_opened"),
        "unit": (d.get("quantity_unit_stock") or {}).get("name"),
    }


def _booked(rows: Any) -> dict[str, Any]:
    rows = rows if isinstance(rows, list) else []
    ids = sorted({str(r.get("transaction_id")) for r in rows if r.get("transaction_id")})
    return {
        "transaction_id": ids[0] if len(ids) == 1 else None,
        "transaction_ids": ids,
        "bookings": len(rows),
    }


async def _product(ref: Ref) -> dict[str, Any]:
    return await resolve("product", ref)


@TOOLS.write(
    "Add stock of a product (e.g. after buying it): `amount` in the product's stock unit, "
    "optional due date (default: the product's default), price per unit, location (default: "
    "the product's default location) and store. " + TARE_NOTE + " " + UNDO_HINT + " " + WRITE_NOTE
)
async def stock_add(
    product: Annotated[Ref, ref_field("product")],
    amount: Amount,
    best_before_date: Date | None = None,
    price: Annotated[float | None, Field(ge=0, description="Price per stock unit")] = None,
    location: Annotated[Ref | None, ref_field("location")] = None,
    store: Annotated[Ref | None, ref_field("store (shopping location)")] = None,
) -> dict[str, Any]:
    p = await _product(product)
    body: dict[str, Any] = {"amount": amount, "transaction_type": "purchase"}
    if best_before_date:
        body["best_before_date"] = best_before_date
    if price is not None:
        body["price"] = price
    if (loc := await resolve_optional("location", location)) is not None:
        body["location_id"] = loc
    if (shop := await resolve_optional("shopping_location", store)) is not None:
        body["shopping_location_id"] = shop
    rows = await writer().post(f"/stock/products/{p['id']}/add", body)
    return {
        "product": {"id": p["id"], "name": p.get("name")},
        "added": amount,
        **_booked(rows),
        "now_in_stock": await _after(int(p["id"])),
    }


@TOOLS.write(
    "Consume stock of a product (used up, or thrown away with `spoiled`), oldest due first, "
    "optionally only from `location`. Grocy refuses more than is in stock. "
    + TARE_NOTE
    + " "
    + UNDO_HINT
    + " "
    + WRITE_NOTE
)
async def stock_consume(
    product: Annotated[Ref, ref_field("product")],
    amount: Amount,
    spoiled: bool = False,
    location: Annotated[Ref | None, ref_field("location")] = None,
) -> dict[str, Any]:
    p = await _product(product)
    body: dict[str, Any] = {"amount": amount, "spoiled": spoiled, "transaction_type": "consume"}
    if (loc := await resolve_optional("location", location)) is not None:
        body["location_id"] = loc
    rows = await writer().post(f"/stock/products/{p['id']}/consume", body)
    return {
        "product": {"id": p["id"], "name": p.get("name")},
        "consumed": amount,
        "spoiled": spoiled,
        **_booked(rows),
        "now_in_stock": await _after(int(p["id"])),
    }


@TOOLS.write(
    "Mark units of a product as opened (e.g. an opened bottle of milk), which can shorten "
    "its due date. " + UNDO_HINT + " " + WRITE_NOTE
)
async def stock_open(
    product: Annotated[Ref, ref_field("product")],
    amount: Amount = 1,
) -> dict[str, Any]:
    p = await _product(product)
    rows = await writer().post(f"/stock/products/{p['id']}/open", {"amount": amount})
    return {
        "product": {"id": p["id"], "name": p.get("name")},
        "opened": amount,
        **_booked(rows),
        "now_in_stock": await _after(int(p["id"])),
    }


@TOOLS.write(
    "Move stock of a product to another location. `from_location` may be left out when the "
    "product is stored in only one place. " + UNDO_HINT + " " + WRITE_NOTE
)
async def stock_transfer(
    product: Annotated[Ref, ref_field("product")],
    amount: Amount,
    to_location: Annotated[Ref, ref_field("location")],
    from_location: Annotated[Ref | None, ref_field("location")] = None,
) -> dict[str, Any]:
    p = await _product(product)
    to_id = await resolve_id("location", to_location)
    from_id = await resolve_optional("location", from_location)
    if from_id is None:
        here = await grocy().get(f"/stock/products/{p['id']}/locations") or []
        if len(here) != 1:
            where = ", ".join(f"{h.get('location_name')} (id {h.get('location_id')})" for h in here)
            raise ToolInputError(
                f"{p.get('name')} is stored in {len(here)} locations"
                + (f" ({where})" if where else "")
                + "; give from_location"
            )
        from_id = int(here[0]["location_id"])
    require(from_id != to_id, "from_location and to_location are the same")
    rows = await writer().post(
        f"/stock/products/{p['id']}/transfer",
        {"amount": amount, "location_id_from": from_id, "location_id_to": to_id},
    )
    return {
        "product": {"id": p["id"], "name": p.get("name")},
        "moved": amount,
        "from_location_id": from_id,
        "to_location_id": to_id,
        **_booked(rows),
    }


@TOOLS.write(
    "Correct a product's stock to an absolute amount after counting it (an inventory "
    "correction): this replaces the current amount, it does not add to it. Optional due "
    "date and location apply to any amount added. " + TARE_NOTE + " " + UNDO_HINT + " " + WRITE_NOTE
)
async def stock_inventory(
    product: Annotated[Ref, ref_field("product")],
    new_amount: Annotated[float, Field(ge=0, le=1_000_000)],
    best_before_date: Date | None = None,
    location: Annotated[Ref | None, ref_field("location")] = None,
) -> dict[str, Any]:
    p = await _product(product)
    before = await _after(int(p["id"]))
    body: dict[str, Any] = {"new_amount": new_amount}
    if best_before_date:
        body["best_before_date"] = best_before_date
    if (loc := await resolve_optional("location", location)) is not None:
        body["location_id"] = loc
    rows = await writer().post(f"/stock/products/{p['id']}/inventory", body)
    return {
        "product": {"id": p["id"], "name": p.get("name")},
        "was": before.get("amount"),
        **_booked(rows),
        "now_in_stock": await _after(int(p["id"])),
    }


@TOOLS.write(
    "Undo one stock booking (add, consume, open, transfer or inventory correction) by its "
    "transaction_id, from the result of that change or from stock_journal. Grocy refuses a "
    "transaction that was already undone. " + WRITE_NOTE
)
async def stock_undo(
    transaction_id: Annotated[str, TRANSACTION_ID],
) -> dict[str, Any]:
    rows = await grocy().objects("stock_log", query=[f"transaction_id={transaction_id}"])
    require(bool(rows), f"no stock transaction {transaction_id}")
    await writer().post(f"/stock/transactions/{transaction_id}/undo")
    return {
        "undone": transaction_id,
        "bookings": len(rows),
        "product_ids": sorted({r.get("product_id") for r in rows}),
    }


# ------------------------------------------------------------------ stock entry edits


def _due(value: str) -> str:
    if value == "never":
        return NEVER
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:  # Grocy would store a date that does not exist as null
        raise ToolInputError(f"{value} is not a date") from None


async def _entry(entry_id: int) -> dict[str, Any]:
    e = await grocy().get(f"/stock/entry/{entry_id}")
    if not isinstance(e, dict):  # Grocy answers null for an entry that does not exist
        raise ToolInputError(f"no stock entry with id {entry_id}")
    return e


async def _product_entries(product_id: int) -> list[dict[str, Any]]:
    return await grocy().objects("stock", query=[f"product_id={product_id}", "amount>0"])


def _merge_key(e: dict[str, Any]) -> tuple[Any, ...]:
    return (flag(e.get("open")), *(e.get(k) for k in MERGE_KEYS))


def _mergeable(e: dict[str, Any]) -> bool:
    return not str(e.get("stock_id") or "").startswith("x")


async def _edit(
    e: dict[str, Any], changes: dict[str, Any], before: list[dict[str, Any]]
) -> dict[str, Any]:
    """Re-check the entry, PUT all of it with `changes`, then see whether Grocy merged it.
    `before` is the product's entries, read before the edit."""
    entry_id = e["id"]
    now = await _entry(entry_id)
    if any(now.get(k) != e.get(k) for k in (*ENTRY_SENT, "open", "opened_date")):
        raise ToolInputError(f"stock entry {entry_id} changed since it was checked; read it again")
    body = {k: e.get(k) for k in ENTRY_SENT} | {"open": flag(e.get("open"))} | changes
    rows = await writer().put(f"/stock/entry/{entry_id}", body)
    tx = sorted({str(r["transaction_id"]) for r in rows or [] if r.get("transaction_id")})
    merged_into = None
    after = await grocy().get(f"/stock/entry/{entry_id}")
    if not isinstance(after, dict) or float(after.get("amount") or 0) > float(e["amount"]):
        # Grocy merged identical entries into the one with the highest id: the one that grew.
        was = {r["id"]: float(r.get("amount") or 0) for r in before}
        grown = [
            r
            for r in await _product_entries(int(e["product_id"]))
            if float(r.get("amount") or 0) > was.get(r["id"], 0)
        ]
        merged_into = {"id": grown[-1]["id"], "amount": grown[-1].get("amount")} if grown else {}
    return {
        "transaction_id": tx[0] if tx else None,
        "undoable": merged_into is None,
        "merged_into": merged_into,
        "after": {"best_before_date": body["best_before_date"], "note": body["note"]},
    }


@TOOLS.write(
    "Change one stock entry's due date (`YYYY-MM-DD`, or `never`) and/or its note (an empty "
    "string clears it), by entry id from stock_entries, e.g. to fix a wrong due date. "
    "Amount, location, opened state, purchase date, price and store stay as they are. The "
    "entry is read again just before the change; if it changed meanwhile, nothing is sent. "
    + MERGE_NOTE
    + " "
    + WRITE_NOTE,
    access=Access.FULL,
    annotations=DESTROYS,
)
async def stock_entry_update(
    entry_id: Id,
    best_before_date: DueDate | None = None,
    note: Text | None = None,
) -> dict[str, Any]:
    require(
        best_before_date is not None or note is not None, "give best_before_date or note to change"
    )
    changes: dict[str, Any] = {}
    if best_before_date is not None:
        changes["best_before_date"] = _due(best_before_date)
    if note is not None:
        changes["note"] = note or None  # "" clears it
    e = await _entry(entry_id)
    p = await grocy().object("products", int(e["product_id"]))
    result: dict[str, Any] = {
        "entry_id": entry_id,
        "product": {"id": p["id"], "name": p.get("name")},
        "before": {"best_before_date": e.get("best_before_date"), "note": e.get("note")},
    }
    changes = {k: v for k, v in changes.items() if e.get(k) != v}
    if not changes:
        return result | {"unchanged": True, "after": result["before"], "transaction_id": None}
    edit = await _edit(e, changes, await _product_entries(int(e["product_id"])))
    locations = await names("locations")
    return (
        result
        | {"unchanged": False}
        | edit
        | {
            "unchanged_fields": {
                "amount": e.get("amount"),
                "location": locations.get(e.get("location_id") or 0),
                "opened": flag(e.get("open")),
                "purchased_date": e.get("purchased_date"),
                "price": e.get("price"),
            }
        }
    )

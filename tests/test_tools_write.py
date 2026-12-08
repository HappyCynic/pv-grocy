# SPDX-FileCopyrightText: 2026 Happy Cynic Software LLC
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from .conftest import Harness
from .fakegrocy import API_KEY, TODAY, FakeGrocy


def amount(fake: FakeGrocy, pid: int) -> float:
    return fake.amount(pid)


async def test_stock_add_consume_and_undo(h: Harness, fake: FakeGrocy) -> None:
    out = await h.call(
        "stock_add",
        as_="writer",
        product="Milk",
        amount=3,
        best_before_date="2026-12-01",
        price=1.1,
        location="Pantry",
        store="Corner shop",
    )
    assert out["now_in_stock"]["amount"] == 5 and out["bookings"] == 1
    entry = fake.db["stock"][-1]
    assert (entry["location_id"], entry["price"], entry["best_before_date"]) == (
        2,
        1.1,
        "2026-12-01",
    )
    c = await h.call("stock_consume", as_="writer", product="Milk", amount=4, spoiled=True)
    assert c["now_in_stock"]["amount"] == 1 and c["bookings"] == 2  # oldest due first, two entries
    assert all(r["spoiled"] for r in fake.db["stock_log"][-2:])
    await h.call("stock_undo", as_="writer", transaction_id=c["transaction_id"])
    assert amount(fake, 1) == 5
    await h.call("stock_undo", as_="writer", transaction_id=out["transaction_id"])
    assert amount(fake, 1) == 2
    assert "already undone" in await h.error(
        "stock_undo", as_="writer", transaction_id=out["transaction_id"]
    )
    assert "no stock transaction" in await h.error(
        "stock_undo", as_="writer", transaction_id="abcdef123"
    )


async def test_stock_add_leaves_the_default_due_date_to_grocy(
    h: Harness, fake: FakeGrocy, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies: list[dict[str, Any]] = []
    add = fake.add

    def spy(pid: int, amount: float, body: dict[str, Any], *args: Any) -> Any:
        bodies.append(dict(body))
        return add(pid, amount, body, *args)

    monkeypatch.setattr(fake, "add", spy)
    await h.call("stock_add", as_="writer", product="Almond milk", amount=1)  # default 0 days
    assert "best_before_date" not in bodies[0]
    assert fake.db["stock"][-1]["best_before_date"] == TODAY


async def test_intake_descriptions_state_the_default_due_date(h: Harness) -> None:
    tools = {t.name: t.description or "" for t in await h.mcp.list_tools()}
    for name in ("stock_add", "stock_inventory", "workflow_stock_intake_apply"):
        assert "default_best_before_days" in tools[name], name
        assert "0 means today, -1 means never" in tools[name], name
        assert "stock_entry_update" in tools[name], name


async def test_consume_only_from_a_location(h: Harness) -> None:
    assert "cannot be >" in await h.error(
        "stock_consume", as_="writer", product="Milk", amount=1, location="Pantry"
    )


async def test_open_transfer_inventory(h: Harness, fake: FakeGrocy) -> None:
    o = await h.call("stock_open", as_="writer", product="Eggs")
    assert o["now_in_stock"]["amount_opened"] == 4
    t = await h.call(
        "stock_transfer", as_="writer", product="Eggs", amount=1, to_location="Freezer"
    )
    assert (t["from_location_id"], t["to_location_id"]) == (1, 3)
    msg = await h.error(
        "stock_transfer", as_="writer", product="Eggs", amount=1, to_location="Pantry"
    )
    assert "stored in 2 locations" in msg and "give from_location" in msg
    assert "the same" in await h.error(
        "stock_transfer",
        as_="writer",
        product="Eggs",
        amount=1,
        to_location="Fridge",
        from_location="Fridge",
    )
    i = await h.call("stock_inventory", as_="writer", product="Flour", new_amount=5)
    assert i["was"] == 1 and i["now_in_stock"]["amount"] == 5
    await h.call("stock_inventory", as_="writer", product="Flour", new_amount=0)
    assert amount(fake, 4) == 0


async def test_shopping_list_writes(h: Harness, fake: FakeGrocy) -> None:
    await h.call("shopping_list_add", as_="writer", product="Milk", amount=1)
    assert fake.get_row("shopping_list", 1)["amount"] == 3  # type: ignore[index]
    note = await h.call(
        "shopping_list_add", as_="writer", note="Birthday candles", shopping_list="Hardware"
    )
    assert fake.get_row("shopping_list", note["item_id"])["shopping_list_id"] == 2  # type: ignore[index]
    assert "give a product or a note" in await h.error("shopping_list_add", as_="writer")
    await h.call("shopping_list_update", as_="writer", item_id=2, done=True, note="Tall candles")
    assert fake.get_row("shopping_list", 2) | {} == {
        **fake.get_row("shopping_list", 2),
        "done": 1,
        "note": "Tall candles",
    }  # type: ignore[operator]
    assert "nothing to change" in await h.error("shopping_list_update", as_="writer", item_id=2)
    assert "no shopping list item 99" in await h.error(
        "shopping_list_update", as_="writer", item_id=99, done=True
    )
    await h.call("shopping_list_remove", as_="writer", item_id=2)
    assert fake.get_row("shopping_list", 2) is None
    out = await h.call("shopping_list_add_missing", as_="writer")
    assert out["items_after"] == out["items_before"] + 1  # Eggs below minimum
    await h.call("shopping_list_clear", as_="admin")
    assert [i for i in fake.db["shopping_list"] if i["shopping_list_id"] == 1] == []


async def test_recipe_writes(h: Harness, fake: FakeGrocy) -> None:
    r = await h.call(
        "recipe_create",
        as_="writer",
        name="Scrambled eggs",
        servings=2,
        ingredients=[
            {"product": "Eggs", "amount": 3, "group": "Main"},
            {"product": "milk", "amount": 0.5, "note": "splash"},
        ],
    )
    assert r["ingredients_added"] == 2
    pos = [p for p in fake.db["recipes_pos"] if p["recipe_id"] == r["id"]]
    assert [(p["product_id"], p["qu_id"], p.get("ingredient_group")) for p in pos] == [
        (3, 1, "Main"),
        (1, 3, None),
    ]
    before = len(fake.db["recipes"])
    msg = await h.error(
        "recipe_create",
        as_="writer",
        name="Bad",
        ingredients=[{"product": "Eggs", "amount": 1}, {"product": "almond", "amount": 1}],
    )
    assert msg.startswith(
        "Error executing tool recipe_create: ingredients[1]: no product is named exactly"
    )
    assert len(fake.db["recipes"]) == before  # nothing created
    await h.call("recipe_update", as_="writer", recipe="Scrambled eggs", servings=4)
    assert fake.get_row("recipes", r["id"])["desired_servings"] == 4  # type: ignore[index]
    added = await h.call(
        "recipe_ingredient_add", as_="writer", recipe=r["id"], product="Flour", amount=1
    )
    assert "is not in 'Pancakes'" in await h.error(
        "recipe_ingredient_remove",
        as_="writer",
        recipe="Pancakes",
        ingredient_id=added["ingredient_id"],
    )
    await h.call(
        "recipe_ingredient_remove",
        as_="writer",
        recipe=r["id"],
        ingredient_id=added["ingredient_id"],
    )
    assert fake.get_row("recipes_pos", added["ingredient_id"]) is None


async def test_recipe_create_partial_failure_says_what_exists(h: Harness, fake: FakeGrocy) -> None:
    fake.fail("POST", "/objects/recipes_pos", "read_timeout")
    msg = await h.error(
        "recipe_create", as_="writer", name="Toast", ingredients=[{"product": "Flour", "amount": 1}]
    )
    assert "was created (id" in msg and "only 0 of 1 ingredients" in msg


async def test_recipe_consume_partial_and_undo(h: Harness, fake: FakeGrocy) -> None:
    out = await h.call("recipe_consume", as_="writer", recipe="Pancakes")
    assert (amount(fake, 1), amount(fake, 3), amount(fake, 4)) == (
        1,
        2,
        0,
    )  # flour: only the 1 there
    await h.call("stock_undo", as_="writer", transaction_id=out["transaction_id"])
    assert (amount(fake, 1), amount(fake, 3), amount(fake, 4)) == (2, 4, 1)


async def test_recipe_and_meal_plan_to_shopping_list(h: Harness, fake: FakeGrocy) -> None:
    out = await h.call("recipe_add_missing_to_shopping_list", as_="writer", recipe="Pancakes")
    assert (
        any(i["product_id"] == 4 for i in fake.db["shopping_list"])
        and out["can_be_made_with_shopping_list"]
    )
    fake.db["shopping_list"] = []
    await h.call(
        "recipe_add_missing_to_shopping_list",
        as_="writer",
        recipe="Pancakes",
        exclude_products=["Flour"],
    )
    assert fake.db["shopping_list"] == []
    week = await h.call("meal_plan_add_missing_to_shopping_list", as_="writer")
    assert (
        week["week"] == "2026-42"
        and week["planned"]
        and (week["from"], week["to"]) == ("2026-10-19", "2026-10-25")
    )
    assert any(i["product_id"] == 4 for i in fake.db["shopping_list"])
    none = await h.call(
        "meal_plan_add_missing_to_shopping_list", as_="writer", week_of="2027-01-02"
    )
    assert none == {
        **none,
        "week": "2027-00",
        "planned": False,
        "from": "2027-01-01",
        "to": "2027-01-03",
    }


async def test_meal_plan_add_remove(h: Harness, fake: FakeGrocy) -> None:
    e = await h.call(
        "meal_plan_add",
        as_="writer",
        day="2026-10-23",
        recipe="Omelette",
        servings=2,
        section="Dinner",
    )
    row = fake.get_row("meal_plan", e["entry_id"])
    assert row and (row["recipe_id"], row["recipe_servings"], row["section_id"], row["type"]) == (
        2,
        2,
        2,
        "recipe",
    )
    n = await h.call("meal_plan_add", as_="writer", day="2026-10-23", note="Eat out")
    assert fake.get_row("meal_plan", n["entry_id"])["type"] == "note"  # type: ignore[index]
    await h.call("meal_plan_remove", as_="writer", entry_id=e["entry_id"])
    assert "no meal plan entry" in await h.error(
        "meal_plan_remove", as_="writer", entry_id=e["entry_id"]
    )


async def test_chores_tasks_batteries_equipment(h: Harness, fake: FakeGrocy) -> None:
    ex = await h.call(
        "chore_execute", as_="writer", chore="Water plants", tracked_time="2026-10-20 08:00"
    )
    assert fake.get_row("chores_log", ex["execution_id"])["tracked_time"] == "2026-10-20 08:00"  # type: ignore[index]
    u = await h.call("chore_undo", as_="writer", chore="Water plants")
    assert u["undone_execution_id"] == ex["execution_id"]
    assert "exactly one" in await h.error("chore_undo", as_="writer")
    await h.call(
        "chore_create",
        as_="writer",
        name="Descale kettle",
        period_type="monthly",
        period_interval=2,
    )
    t = await h.call(
        "task_create",
        as_="writer",
        name="Call plumber",
        due_date="2026-10-25",
        category="Home",
        assigned_to="sam",
    )
    assert fake.get_row("tasks", t["id"])["assigned_to_user_id"] == 2  # type: ignore[index]
    await h.call("task_complete", as_="writer", task_id=t["id"])
    assert fake.get_row("tasks", t["id"])["done"] == 1  # type: ignore[index]
    await h.call("task_undo", as_="writer", task_id=t["id"])
    await h.call("task_delete", as_="admin", task_id=t["id"])
    assert fake.get_row("tasks", t["id"]) is None
    c = await h.call("battery_charge", as_="writer", battery="Remote")
    await h.call("battery_charge_undo", as_="writer", cycle_id=c["cycle_id"])
    assert fake.get_row("battery_charge_cycles", c["cycle_id"])["undone"] == 1  # type: ignore[index]
    b = await h.call("battery_create", as_="writer", name="Smoke alarm", charge_interval_days=365)
    await h.call("battery_update", as_="writer", battery=b["id"], used_in="Hall")
    e = await h.call("equipment_create", as_="writer", name="Kettle")
    await h.call("equipment_update", as_="writer", equipment="kettle", description="1.7 l")
    assert fake.get_row("equipment", e["id"])["description"] == "1.7 l"  # type: ignore[index]


async def test_catalog_and_raw_entities(h: Harness, fake: FakeGrocy) -> None:
    p = await h.call(
        "catalog_create",
        as_="writer",
        entity="products",
        fields={
            "name": "Oat milk",
            "location_id": 1,
            "qu_id_stock": 3,
            "qu_id_purchase": 3,
            "min_stock_amount": 0,
            "active": True,
        },
    )
    assert fake.get_row("products", p["id"])["active"] == 1  # type: ignore[index]  # bools stored as 0/1
    await h.call(
        "catalog_update",
        as_="writer",
        entity="products",
        id=p["id"],
        fields={"min_stock_amount": 2},
    )
    for entity in ("tasks", "api_keys", "stock_log"):
        assert "cannot create" in await h.error(
            "catalog_create", as_="writer", entity=entity, fields={"name": "x"}
        )
    assert "cannot set id" in await h.error(
        "catalog_update", as_="writer", entity="products", id=1, fields={"id": 9}
    )
    assert "no products row with id 99" in await h.error(
        "catalog_update", as_="writer", entity="products", id=99, fields={"name": "x"}
    )
    await h.call("entity_update", as_="admin", entity="tasks", id=1, fields={"description": "soon"})
    await h.call("entity_delete", as_="admin", entity="products", id=p["id"])
    assert fake.get_row("products", p["id"]) is None
    assert "cannot delete" in await h.error("entity_delete", as_="admin", entity="stock_log", id=1)
    assert "cannot create" in await h.error(
        "entity_create", as_="admin", entity="api_keys", fields={"x": 1}
    )


async def test_files_printing_sharing_link(h: Harness, fake: FakeGrocy) -> None:
    data = base64.b64encode(b"manual").decode()
    await h.call(
        "file_upload",
        as_="admin",
        group="equipmentmanuals",
        file_name="kettle.pdf",
        content_base64=data,
    )
    assert fake.files[("equipmentmanuals", "kettle.pdf")] == b"manual"
    assert "already exists" in await h.error(
        "file_upload",
        as_="admin",
        group="equipmentmanuals",
        file_name="kettle.pdf",
        content_base64=data,
    )
    assert "not valid base64" in await h.error(
        "file_upload", as_="admin", group="userfiles", file_name="a", content_base64="***"
    )
    await h.call("file_delete", as_="admin", group="equipmentmanuals", file_name="kettle.pdf")
    assert ("equipmentmanuals", "kettle.pdf") not in fake.files
    await h.call("print_label", as_="writer", target="product", ref="Milk")
    await h.call("print_label", as_="writer", target="stock_entry", ref=1)
    await h.call("print_shopping_list", as_="writer")
    assert fake.printed == [
        "/stock/products/1/printlabel",
        "/stock/entry/1/printlabel",
        "/print/shoppinglist/thermal",
    ]
    assert "integer" in await h.error("print_label", as_="writer", target="stock_entry", ref="Milk")
    fake.label_printer = False
    assert "not configured" in await h.error("print_label", as_="writer", target="chore", ref=1)
    assert (await h.call("calendar_sharing_link", as_="admin"))["url"].endswith("secret=abc123")


async def test_workflow_apply(h: Harness, fake: FakeGrocy) -> None:
    preview = await h.call(
        "workflow_stock_intake_preview",
        as_="writer",
        items=[
            {"name": "Eggs", "amount": 6},
            {"name": "Flour", "amount": 2, "best_before_date": "2027-01-01"},
        ],
    )
    out = await h.call("workflow_stock_intake_apply", as_="writer", items=preview["apply_items"])
    assert [a["product_id"] for a in out["applied"]] == [3, 4] and all(
        a["transaction_id"] for a in out["applied"]
    )
    assert (amount(fake, 3), amount(fake, 4)) == (10, 3)
    msg = await h.error(
        "workflow_stock_intake_apply", as_="writer", items=[{"product_id": 99, "amount": 1}]
    )
    assert "no products with id 99" in msg
    r = await h.call(
        "workflow_shopping_reconcile_preview",
        as_="writer",
        purchased=[{"product": "Milk", "amount": 5}],
    )
    actions = [{k: v for k, v in a.items() if k != "product"} for a in r["actions"]]
    await h.call("workflow_shopping_reconcile_apply", as_="writer", actions=actions)
    assert fake.get_row("shopping_list", 1) is None
    assert "set_amount needs" in await h.error(
        "workflow_shopping_reconcile_apply",
        as_="writer",
        actions=[{"item_id": 2, "action": "set_amount"}],
    )


async def test_batch_stops_at_the_first_failure(
    h: Harness, fake: FakeGrocy, no_sleep: None
) -> None:
    fake.fail("POST", "/stock/products/3/add", "read_timeout")
    items: list[dict[str, Any]] = [
        {"product_id": 1, "amount": 1},
        {"product_id": 3, "amount": 1},
        {"product_id": 4, "amount": 1},
    ]
    msg = await h.error("workflow_stock_intake_apply", as_="writer", items=items)
    assert "applied 1 of 3 items; item 1 may or may not have been applied" in msg
    assert "items 2 to 2 were not tried" in msg
    assert fake.count("POST", "/stock/products/4/add") == 0
    assert fake.count("POST", "/stock/products/3/add") == 1


async def test_write_limit_counts_batch_items(make_harness: Any, fake: FakeGrocy) -> None:
    h = await make_harness(max_writes=3)
    await h.call("stock_add", as_="writer", product="Milk", amount=1)
    msg = await h.error(
        "workflow_stock_intake_apply", as_="writer", items=[{"product_id": 1, "amount": 1}] * 3
    )
    assert "write limit reached for this token (3 per hour)" in msg and "nothing was changed" in msg
    await h.call(
        "workflow_stock_intake_apply", as_="writer", items=[{"product_id": 1, "amount": 1}] * 2
    )
    assert "write limit" in await h.error("shopping_list_add", as_="writer", note="x")
    await h.call("stock_add", as_="admin", product="Milk", amount=1)  # other tokens unaffected
    assert (await h.call("stock_overview", as_="writer"))["products"]  # reads never limited


@pytest.mark.parametrize(
    "tool", ["task_delete", "entity_delete", "shopping_list_clear", "file_delete"]
)
async def test_write_tokens_cannot_call_full_tools(h: Harness, fake: FakeGrocy, tool: str) -> None:
    before = len(fake.requests)
    assert "Unknown tool" in await h.error(
        tool, as_="writer", task_id=1, entity="tasks", id=1, group="userfiles", file_name="x"
    )
    assert len(fake.requests) == before


# ---------------------------------------------------------------- the fake's stock entry edits
# Behaviour checked against Grocy 4.7.1 (issue #34); the entry edit tools rely on it.


def _grocy(fake: FakeGrocy) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=fake.transport(),
        base_url="http://grocy.test/api",
        headers={"GROCY-API-KEY": API_KEY},
    )


ENTRY_FIELDS = (
    "amount",
    "best_before_date",
    "purchased_date",
    "price",
    "location_id",
    "shopping_location_id",
    "note",
)


def _full_body(e: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {**{k: e.get(k) for k in ENTRY_FIELDS}, "open": bool(e["open"]), **changes}


def _edit_rows(fake: FakeGrocy) -> list[dict[str, Any]]:
    return [r for r in fake.db["stock_log"] if r["transaction_type"].startswith("stock-edit")]


async def test_fake_entry_get_and_unknown_entry(fake: FakeGrocy) -> None:
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        assert (e["id"], e["product_id"], e["amount"], e["opened_date"]) == (1, 1, 2, None)
        r = await c.get("/stock/entry/99")
        assert (r.status_code, r.json()) == (200, None)  # Grocy 4.7.1: null, not 400


async def test_fake_entry_put_overwrites_everything_and_journals_a_pair(fake: FakeGrocy) -> None:
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        r = await c.put("/stock/entry/1", json=_full_body(e, best_before_date="2027-06-30"))
        assert r.status_code == 200
        rows = r.json()
        assert [x["transaction_type"] for x in rows] == ["stock-edit-old", "stock-edit-new"]
        assert len({x["transaction_id"] for x in rows}) == 1
        assert [x["best_before_date"] for x in rows] == ["2026-10-22", "2027-06-30"]
        assert (await c.get("/stock/entry/1")).json() == {**e, "best_before_date": "2027-06-30"}
        # Left-out fields are stored as null, not kept.
        r = await c.put(
            "/stock/entry/1", json={"amount": 2, "open": False, "purchased_date": "2026-10-15"}
        )
        assert r.status_code == 200
        bare = (await c.get("/stock/entry/1")).json()
        assert (bare["best_before_date"], bare["price"], bare["location_id"]) == (None, None, None)


async def test_fake_entry_put_refusals(fake: FakeGrocy) -> None:
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        r = await c.put("/stock/entry/99", json=_full_body(e))
        assert (r.status_code, r.json()["error_message"]) == (400, "Stock does not exist")
        assert (await c.put("/stock/entry/1", json={"open": False})).status_code == 400
        before = len(fake.db["stock_log"])
        no_open = _full_body(e, best_before_date="2027-01-01")
        del no_open["open"]
        assert (await c.put("/stock/entry/1", json=no_open)).status_code == 500
        # The old row was journalled before the update failed; the entry is unchanged.
        assert [x["transaction_type"] for x in fake.db["stock_log"][before:]] == ["stock-edit-old"]
        assert (await c.get("/stock/entry/1")).json() == e
        # Not a real date: Grocy accepts it and stores null.
        await c.put("/stock/entry/1", json=_full_body(e, best_before_date="2027-02-30"))
        assert (await c.get("/stock/entry/1")).json()["best_before_date"] is None
        r = await c.put("/objects/stock/1", json={"best_before_date": "2027-01-01"})
        assert r.status_code == 400 and "not exposed" in r.json()["error_message"]


async def test_fake_entry_opened_date(fake: FakeGrocy) -> None:
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        await c.put("/stock/entry/1", json=_full_body(e, open=True))
        opened = (await c.get("/stock/entry/1")).json()
        assert (opened["open"], opened["opened_date"]) == (1, TODAY)
        row = fake.get_row("stock", 1)
        assert row is not None
        row["opened_date"] = "2026-10-18"
        await c.put("/stock/entry/1", json=_full_body(opened, best_before_date="2027-01-01"))
        assert (await c.get("/stock/entry/1")).json()["opened_date"] == "2026-10-18"  # kept
        await c.put("/stock/entry/1", json=_full_body(opened, open=False))
        closed = (await c.get("/stock/entry/1")).json()
        assert (closed["open"], closed["opened_date"]) == (0, None)


async def test_fake_entry_undo_restores_all_but_the_store(fake: FakeGrocy) -> None:
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        body = _full_body(e, best_before_date="2027-06-30", note="x", shopping_location_id=2)
        rows = (await c.put("/stock/entry/1", json=body)).json()
        r = await c.post(f"/stock/transactions/{rows[0]['transaction_id']}/undo")
        assert r.status_code == 204
        assert (await c.get("/stock/entry/1")).json() == {**e, "shopping_location_id": 2}
        assert all(x["undone"] for x in _edit_rows(fake))


def sibling(fake: FakeGrocy, **changes: Any) -> dict[str, Any]:
    """A second entry of Milk, identical to entry 1 but for its amount and due date."""
    first = fake.get_row("stock", 1)
    assert first is not None
    new_id = fake.next_id("stock")
    e = {
        **first,
        "id": new_id,
        "amount": 3,
        "best_before_date": "2026-11-05",
        "stock_id": f"sib{new_id}",
        **changes,
    }
    fake.db["stock"].append(e)
    return e


async def test_fake_compacts_identical_entries_after_an_edit(fake: FakeGrocy) -> None:
    sib = sibling(fake)
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        body = _full_body(e, best_before_date="2026-11-05")
        rows = (await c.put("/stock/entry/1", json=body)).json()
        assert (await c.get("/stock/entry/1")).json() is None  # merged into the higher id
        assert (await c.get(f"/stock/entry/{sib['id']}")).json()["amount"] == 5
        r = await c.post(f"/stock/transactions/{rows[0]['transaction_id']}/undo")
        assert r.status_code == 400
        assert r.json()["error_message"] == "Booking does not exist or was already undone"
    assert fake.amount(1) == 5


@pytest.mark.parametrize(
    "case", ["x_stock_id", "stock_userfield", "other_price", "other_store", "other_note"]
)
async def test_fake_does_not_compact_entries_that_differ(fake: FakeGrocy, case: str) -> None:
    changes: dict[str, Any] = {
        "x_stock_id": {"stock_id": "x123"},
        "stock_userfield": {},
        "other_price": {"price": 9.99},
        "other_store": {"shopping_location_id": 1},
        "other_note": {"note": "gift"},
    }[case]
    sib = sibling(fake, **changes)
    if case == "stock_userfield":  # Grocy leaves out entries with a stock userfield value
        fake.db["userfields"].append({"id": 1, "entity": "stock", "name": "batch"})
        fake.userfield_values[("stock", sib["stock_id"])] = {"batch": "L42"}
    async with _grocy(fake) as c:
        e = (await c.get("/stock/entry/1")).json()
        await c.put("/stock/entry/1", json=_full_body(e, best_before_date="2026-11-05"))
        assert (await c.get("/stock/entry/1")).json()["amount"] == 2
        assert (await c.get(f"/stock/entry/{sib['id']}")).json()["amount"] == 3


@pytest.mark.parametrize("case", ["userfield_without_values", "empty_value", "empty_note"])
async def test_fake_compacts_entries_grocy_treats_as_identical(fake: FakeGrocy, case: str) -> None:
    sib = sibling(fake, note="" if case == "empty_note" else None)  # entry 1's note is null
    if case != "empty_note":  # a stock userfield exists, but these entries have no value
        fake.db["userfields"].append({"id": 1, "entity": "stock", "name": "batch"})
    if case == "empty_value":
        fake.userfield_values[("stock", sib["stock_id"])] = {"batch": ""}
    async with _grocy(fake) as c:
        assert (await c.get(f"/userfields/stock/{sib['stock_id']}")).json() == (
            {} if case == "empty_note" else {"batch": "" if case == "empty_value" else None}
        )
        e = (await c.get("/stock/entry/1")).json()
        await c.put("/stock/entry/1", json=_full_body(e, best_before_date="2026-11-05"))
        assert (await c.get("/stock/entry/1")).json() is None
        assert (await c.get(f"/stock/entry/{sib['id']}")).json()["amount"] == 5


@pytest.mark.parametrize(
    ("days", "due"), [(0, TODAY), (5, "2026-10-25"), (-1, "2999-12-31"), (None, TODAY)]
)
async def test_fake_default_due_date_on_add(fake: FakeGrocy, days: int | None, due: str) -> None:
    flour = fake.get_row("products", 4)
    assert flour is not None
    if days is None:
        flour.pop("default_best_before_days", None)  # Grocy's column default is 0
    else:
        flour["default_best_before_days"] = days
    async with _grocy(fake) as c:
        await c.post("/stock/products/4/add", json={"amount": 1})
    assert fake.db["stock"][-1]["best_before_date"] == due


# ---------------------------------------------------------------- stock_entry_update


def _opened_in_the_pantry(fake: FakeGrocy) -> dict[str, Any]:
    e = fake.get_row("stock", 1)
    assert e is not None
    e.update(open=1, opened_date="2026-10-18", location_id=2, shopping_location_id=1)
    return dict(e)


async def test_stock_entry_update_fixes_a_due_date_and_undo(h: Harness, fake: FakeGrocy) -> None:
    before = _opened_in_the_pantry(fake)
    out = await h.call("stock_entry_update", entry_id=1, best_before_date="2027-06-30")
    assert fake.get_row("stock", 1) == dict(before, best_before_date="2027-06-30")
    assert fake.count("PUT", "/stock/entry/1") == 1
    assert out["product"] == {"id": 1, "name": "Milk"}
    assert out["before"] == {"best_before_date": "2026-10-22", "note": None}
    assert out["after"] == {"best_before_date": "2027-06-30", "note": None}
    assert out["unchanged_fields"] == {
        "amount": 2,
        "location": "Pantry",
        "opened": True,
        "purchased_date": "2026-10-15",
        "price": 1.2,
    }
    assert out["transaction_id"] and out["undoable"] is True and out["merged_into"] is None
    await h.call("stock_undo", transaction_id=out["transaction_id"])
    assert fake.get_row("stock", 1) == before


async def test_stock_entry_update_never_and_note(
    h: Harness, fake: FakeGrocy, caplog: pytest.LogCaptureFixture
) -> None:
    await h.call("stock_entry_update", entry_id=1, best_before_date="never")
    assert fake.db["stock"][0]["best_before_date"] == "2999-12-31"
    with caplog.at_level("INFO", logger="pv_grocy.audit"):
        out = await h.call("stock_entry_update", entry_id=1, note="secret keep cold")
    assert out["after"] == {"best_before_date": "2999-12-31", "note": "secret keep cold"}
    (line,) = [json.loads(r.getMessage()) for r in caplog.records if r.name == "pv_grocy.audit"]
    assert line["args"] == {"entry_id": 1, "note": "<16 chars>"} and "secret" not in caplog.text
    await h.call("stock_entry_update", entry_id=1, note="")
    assert fake.db["stock"][0]["note"] is None


async def test_stock_entry_update_refusals(h: Harness, fake: FakeGrocy) -> None:
    sent = len(fake.requests)
    for date in ("2027-02-30", "30.06.2027"):
        await h.error("stock_entry_update", entry_id=1, best_before_date=date)
    assert "best_before_date or note" in await h.error("stock_entry_update", entry_id=1)
    assert len(fake.requests) == sent  # input errors: nothing reached Grocy
    assert "no stock entry with id 99" in await h.error(
        "stock_entry_update", entry_id=99, best_before_date="2027-01-01"
    )
    out = await h.call("stock_entry_update", entry_id=1, best_before_date="2026-10-22")
    assert out["unchanged"] is True and out["transaction_id"] is None
    assert fake.count("PUT", "/stock/entry") == 0


@pytest.mark.parametrize("token", ["reader", "writer"])
async def test_stock_entry_edits_need_full_access(h: Harness, fake: FakeGrocy, token: str) -> None:
    edits: list[tuple[str, dict[str, Any]]] = [
        ("stock_entry_update", {"entry_id": 1, "best_before_date": "2027-01-01"}),
        ("stock_entries_bulk_update", {"updates": [{"entry_id": 1, "best_before_date": "never"}]}),
    ]
    sent = len(fake.requests)
    for tool, args in edits:
        assert "Unknown tool" in await h.error(tool, as_=token, **args)
    assert len(fake.requests) == sent


async def test_stock_entry_update_reports_a_merge(h: Harness, fake: FakeGrocy) -> None:
    sib = sibling(fake)
    other = sibling(fake, best_before_date="2026-12-01")
    out = await h.call("stock_entry_update", entry_id=1, best_before_date="2026-11-05")
    assert out["merged_into"] == {"id": sib["id"], "amount": 5}
    assert out["undoable"] is False and out["transaction_id"]
    assert fake.amount(1) == 8 and fake.entry(1) is None
    # The edited entry has the higher id, so it is the one that remains.
    out = await h.call("stock_entry_update", entry_id=other["id"], best_before_date="2026-11-05")
    assert out["merged_into"] == {"id": other["id"], "amount": 8} and out["undoable"] is False


@pytest.mark.parametrize(("field", "value"), [("amount", 1), ("price", 9.99)])
async def test_stock_entry_update_rechecks_before_writing(
    h: Harness, fake: FakeGrocy, monkeypatch: pytest.MonkeyPatch, field: str, value: Any
) -> None:
    reads = 0
    entry = fake.entry

    def changes_on_second_read(eid: int) -> dict[str, Any] | None:
        nonlocal reads
        reads += 1
        if reads == 2:  # someone consumes or edits it between our read and our PUT
            fake.db["stock"][0][field] = value
        return entry(eid)

    monkeypatch.setattr(fake, "entry", changes_on_second_read)
    msg = await h.error("stock_entry_update", entry_id=1, best_before_date="2027-01-01")
    assert "changed since it was checked" in msg and "read it again" in msg
    assert fake.count("PUT", "/stock/entry") == 0


# ---------------------------------------------------------------- stock_entries_bulk_update

THREE = [
    {"entry_id": 1, "best_before_date": "2027-01-01"},
    {"entry_id": 2, "best_before_date": "2027-02-01"},
    {"entry_id": 3, "best_before_date": "never"},
]


async def test_bulk_dry_run_writes_nothing(h: Harness, fake: FakeGrocy) -> None:
    updates = [dict(THREE[0]), {"entry_id": 2, "best_before_date": "2026-11-01"}, dict(THREE[2])]
    out = await h.call("stock_entries_bulk_update", updates=updates, dry_run=True)
    assert out["dry_run"] is True
    assert [(i["entry_id"], i["from"], i["to"], i["status"]) for i in out["items"]] == [
        (1, "2026-10-22", "2027-01-01", "would_change"),
        (2, "2026-11-01", "2026-11-01", "unchanged"),
        (3, "2027-06-01", "2999-12-31", "would_change"),
    ]
    assert out["items"][0]["product"] == {"id": 1, "name": "Milk"}
    assert all(m == "GET" for m, _ in fake.requests)


async def test_bulk_dry_run_predicts_merges(h: Harness, fake: FakeGrocy) -> None:
    b = sibling(fake)  # Milk like entry 1 (A), due 2026-11-05, higher id
    updates = [
        {"entry_id": b["id"], "best_before_date": "2026-10-22"},
        {"entry_id": 1, "best_before_date": "2027-01-01"},
    ]
    out = await h.call("stock_entries_bulk_update", updates=updates, dry_run=True)
    first, second = out["items"]
    assert (first["status"], first["merge_with"], first["merged_into"]) == (
        "would_merge",
        [1],
        b["id"],
    )
    assert second["status"] == "would_fail" and "item 0" in second["reason"]
    assert all(m == "GET" for m, _ in fake.requests)


@pytest.mark.parametrize("case", ["userfield_without_values", "empty_note", "userfield_value"])
async def test_bulk_dry_run_predicts_merges_as_grocy_does(
    h: Harness, fake: FakeGrocy, case: str
) -> None:
    b = sibling(fake, note="" if case == "empty_note" else None)  # entry 1's note is null
    if case != "empty_note":
        fake.db["userfields"].append({"id": 1, "entity": "stock", "name": "batch"})
    if case == "userfield_value":
        fake.userfield_values[("stock", b["stock_id"])] = {"batch": "L42"}
    updates = [{"entry_id": 1, "best_before_date": "2026-11-05"}]
    preview = await h.call("stock_entries_bulk_update", updates=updates, dry_run=True)
    out = await h.call("stock_entries_bulk_update", updates=updates)
    if case == "userfield_value":
        assert preview["items"][0]["status"] == "would_change"
        assert out["applied"][0]["undoable"] is True
    else:
        assert preview["items"][0]["status"] == "would_merge"
        assert preview["items"][0]["merged_into"] == b["id"]
        assert out["applied"][0]["merged_into"] == {"id": b["id"], "amount": 5}


async def test_bulk_dry_run_counts_once(make_harness: Any, fake: FakeGrocy) -> None:
    h = await make_harness(max_writes=3)
    for n in range(7):
        sibling(fake, best_before_date=f"2027-01-{n + 10:02d}")
    updates = [{"entry_id": e["id"], "best_before_date": "never"} for e in fake.db["stock"]]
    assert len(updates) == 10
    await h.call("stock_entries_bulk_update", as_="admin", updates=updates, dry_run=True)
    await h.call("stock_entries_bulk_update", as_="admin", updates=updates[:2])
    assert "write limit" in await h.error(
        "stock_entries_bulk_update", as_="admin", updates=updates[2:3]
    )


async def test_bulk_apply(h: Harness, fake: FakeGrocy) -> None:
    before = {e["id"]: dict(e) for e in fake.db["stock"]}
    out = await h.call("stock_entries_bulk_update", updates=THREE)
    assert [(i["entry_id"], i["status"]) for i in out["applied"]] == [
        (1, "applied"),
        (2, "applied"),
        (3, "applied"),
    ]
    assert all(i["transaction_id"] and i["undoable"] for i in out["applied"])
    assert out["applied"][0]["product"] == {"id": 1, "name": "Milk"}
    for e, u in zip(fake.db["stock"], ["2027-01-01", "2027-02-01", "2999-12-31"], strict=True):
        assert e == dict(before[e["id"]], best_before_date=u)


async def test_bulk_stops_at_a_timeout_and_runs_again_safely(
    h: Harness, fake: FakeGrocy, no_sleep: None
) -> None:
    fake.fail("PUT", "/stock/entry/2", "read_timeout")
    msg = await h.error("stock_entries_bulk_update", updates=THREE)
    assert "applied 1 of 3 items; item 1 may or may not have been applied" in msg
    assert "items 2 to 2 were not tried" in msg
    assert fake.count("PUT", "/stock/entry/2") == 1 and fake.count("PUT", "/stock/entry/3") == 0
    out = await h.call("stock_entries_bulk_update", updates=THREE)
    # The fake applied the timed-out PUT, so both first items are already done.
    assert [i["status"] for i in out["applied"]] == ["unchanged", "unchanged", "applied"]
    assert fake.count("PUT", "/stock/entry/1") == 1 and fake.count("PUT", "/stock/entry/2") == 1


async def test_bulk_stops_at_an_entry_an_earlier_item_merged_away(
    h: Harness, fake: FakeGrocy
) -> None:
    b = sibling(fake)
    updates = [
        {"entry_id": b["id"], "best_before_date": "2026-10-22"},  # entry 1 merges into it
        {"entry_id": 1, "best_before_date": "2027-01-01"},
    ]
    msg = await h.error("stock_entries_bulk_update", updates=updates)
    assert "applied 1 of 2 items; item 1 failed" in msg and "stock entry 1 no longer exists" in msg
    assert f"'merged_into': {{'id': {b['id']}, 'amount': 5}}" in msg
    assert fake.count("PUT", "/stock/entry/1") == 0
    # Sent again unchanged, the batch is refused as a whole, as its description says.
    sent = fake.count("PUT", "/stock/entry/")
    assert "no stock entry with id 1" in await h.error(
        "stock_entries_bulk_update", updates=updates, dry_run=True
    )
    assert "no stock entry with id 1" in await h.error("stock_entries_bulk_update", updates=updates)
    assert fake.count("PUT", "/stock/entry/") == sent
    out = await h.call("stock_entries_bulk_update", updates=updates[:1])
    assert out["applied"][0]["status"] == "unchanged"
    tools = {t.name: t.description or "" for t in await h.mcp.list_tools()}
    assert (
        "drop each item whose merged_into names another entry"
        in (tools["stock_entries_bulk_update"])
    )


async def test_bulk_refusals(h: Harness, fake: FakeGrocy) -> None:
    sent = len(fake.requests)
    many = [{"entry_id": n, "best_before_date": "never"} for n in range(1, 52)]
    assert "at most 50" in await h.error("stock_entries_bulk_update", updates=many)
    twice = [THREE[0], dict(THREE[0], best_before_date="never")]
    assert "entry 1 appears twice" in await h.error("stock_entries_bulk_update", updates=twice)
    bad = [{"entry_id": 1, "best_before_date": "2027-02-30"}]
    assert "not a date" in await h.error("stock_entries_bulk_update", updates=bad)
    assert len(fake.requests) == sent
    unknown = [THREE[0], {"entry_id": 99, "best_before_date": "never"}]
    assert "no stock entry with id 99" in await h.error(
        "stock_entries_bulk_update", updates=unknown
    )
    assert fake.count("PUT", "/stock/entry") == 0

# Design

## Context

Stock write tools live in `src/pv_grocy/writes/stock.py` and send their changes through
`writer()` (`grocy_write.py`). Stock read tools live in `src/pv_grocy/tools/stock.py` and use
`grocy()`. Batch tools live in `src/pv_grocy/writes/workflows.py`: they check every id
first, apply items in order and stop at the first failure (`_stopped`, `PartialWrite`), and
each item counts once (`write_cost`).

Grocy 4.7 serves:
- `GET /stock/entry/{entryId}`: one row of the `stock` table (`id`, `product_id`, `amount`,
  `best_before_date`, `purchased_date`, `stock_id`, `price`, `open`, `opened_date`,
  `location_id`, `shopping_location_id`, `note`). It answers 400 for an unknown entry.
- `PUT /stock/entry/{entryId}`: edits that entry. `amount` is required and `open` is read
  from the body. `best_before_date`, `price`, `location_id`, `shopping_location_id`,
  `purchased_date` and `note` are optional, and **any of them left out is stored as null or
  the default**, not kept. Grocy records a `stock-edit-old` / `stock-edit-new` pair with one
  `transaction_id` in the journal and answers with the new journal row(s).
  `POST /stock/transactions/{id}/undo` restores the old values.
- `GET /objects/stock` with `query[]`, `order`, `limit` and `offset`: all stock entries.
  Grocy marks `stock` non-editable, which is why `entity_update` cannot do this edit.
- Adding stock without a `best_before_date` books today plus the product's
  `default_best_before_days`: 0 gives today, and -1 gives `2999-12-31` ("never").

Task 1 checks the points marked "to confirm" below against Grocy 4.7.1 (the devcontainer
image) before any tool is written, and the fake copies what Grocy does.

## Goals / Non-Goals

**Goals:**
- Change one entry's due date and/or note without touching amount, location, opened state,
  purchase date, price or store, and with an undoable journal record.
- Batch the same edit for an audit, with a dry run, ADR-0003 batch semantics and no change
  made twice.
- List entries across all products with due date and location filters, paged.
- Say in tool descriptions what due date Grocy books when none is given.

**Non-Goals:**
- Editing amount, location, price, store or opened state of an entry.
- Rewriting stock through consume and re-add.
- Changing the due date `stock_add` books by default (Grocy decides it; we only describe it).
- Guessing due dates. Any suggestion of a corrected date comes from the client, not from
  pv-grocy.

## Decisions

- **Modules touched:** `src/pv_grocy/writes/stock.py` (both new tools, because they are stock
  bookings that `stock_undo` reverts; the batch tool reuses `_stopped`/`STOP_NOTE` from
  `writes/workflows.py`, or a small shared helper is moved next to them), `src/pv_grocy/tools/stock.py`
  (`stock_entries`), and the descriptions in `writes/stock.py` and `writes/workflows.py`.
  `tools/` still imports nothing from `grocy_write` or `writes`.
- **Access level:** both new tools are `write`. The edit is one journal transaction that
  `stock_undo` reverts, like the other `write`-level stock bookings. If task 1 finds that
  Grocy 4.7.1 cannot undo an entry edit, the tools move to `full` and their descriptions say
  "It cannot be undone." (`NO_UNDO`). ADR-0002 is changed to match before the code.
- **Read, then write the whole entry:** because Grocy's PUT stores a missing field as null,
  `stock_entry_update` reads `GET /stock/entry/{id}` and sends back `amount`, `open`,
  `location_id`, `shopping_location_id`, `price`, `purchased_date`, `best_before_date` and
  `note`. Only the requested fields differ from the values read. Values are sent back as
  read, not normalised, so float amounts and prices round-trip unchanged.
- **Arguments (`stock_entry_update`):** `entry_id` (int, from `stock_entries`),
  `best_before_date` (`YYYY-MM-DD` or `"never"`, mapped to `2999-12-31`; the date is also
  checked as a real calendar date) and `note` (`Text`, where `""` clears it). At least one of
  the two must be given. The result is `{entry_id, product: {id, name}, before:
  {best_before_date, note}, after: {...}, unchanged_fields: {amount, location, opened,
  purchased_date, price}, transaction_id}`. If the requested values equal the current ones,
  nothing is sent and the result says `unchanged: true`. Per ADR-0003 an entry is referenced
  by id only (entries have no names).
- **Concurrent change guard:** just before each PUT the entry is read again. If its amount,
  location or opened state differ from the first read, the call fails ("entry changed since
  it was checked; read it again") and nothing is sent. This keeps the window in which a PUT
  could write back an out-of-date amount small. The window cannot be closed fully, because
  Grocy has no conditional update. The remaining risk is listed below.
- **Batch (`stock_entries_bulk_update`):** `updates: [{entry_id, best_before_date}]`, 1 to
  `BATCH_MAX` (50) items. A batch that names the same `entry_id` twice is refused. `dry_run`
  defaults to false. Notes are not part of the batch; it is for due dates. Steps:
  1. Read every entry before any write. An unknown id fails the whole call with nothing
     written.
  2. With `dry_run`, return per item `{entry_id, product, from, to, status: "would_change" |
     "unchanged"}` and stop. Nothing is sent.
  3. Otherwise apply in order, using the same read/compare/PUT as the single tool. Items
     already at the target date get `unchanged` and are not sent. On the first failure it
     raises `PartialWrite` naming the applied items (with their `transaction_id`s), the
     failed item (failed, or may or may not have been applied) and the items not tried.
  `write_cost` is the number of items, as for every batch. A dry run is still a call to a
  write tool and counts the same way. This keeps the write-limit rule unchanged; with the
  default limit of 60 per hour a large audit takes several batches, or the operator raises
  `max_writes_per_hour`.
- **`stock_entries` across products:** `product` becomes optional. New optional arguments:
  `location` (id or exact name), `due_from` and `due_to` (inclusive `YYYY-MM-DD`). With
  `product` the tool reads `/stock/products/{id}/entries` as today and filters in memory.
  Without it, the tool reads `GET /objects/stock` with `query[]` filters
  (`best_before_date>=…`, `best_before_date<=…`, `location_id=…`) and `order=best_before_date:asc`,
  sorts by `(best_before_date, id)` and pages in memory with `paged()`, so `total` stays.
  Every entry gains `product_id`, `product` (name) and `unit` (stock unit). Existing keys
  stay. `due_from` after `due_to` is an input error. The description states the default page
  size, the cap, `PAGING_NOTE`, that never-expiring entries have `2999-12-31` (so `due_to`
  leaves them out), and that entry ids are for `stock_entry_update`, the batch tool and
  `print_label`.
- **Due-date default on intake:** descriptions of `stock_add`, `stock_inventory` and
  `workflow_stock_intake_apply` say that without `best_before_date` Grocy books today plus
  the product's `default_best_before_days` (0 = today, -1 = never), and point to
  `stock_entry_update` for fixing booked entries. Results are unchanged; pv-grocy keeps
  leaving the choice to Grocy. The fake's `add` applies the product's
  `default_best_before_days` the same way instead of always booking `2999-12-31`.
- **Audit and logging:** both tools go through the existing audit line. `note` is logged by
  length only, and dates, ids and `dry_run` are logged as given. No new log lines.
- **Limits:** batch max `BATCH_MAX` (50). The issue asked for 100, but 50 matches the other
  batch tools and is below the default write limit. `stock_entries` keeps `LIMIT_DEFAULT`
  (50) and `LIMIT_MAX` (200).

Alternatives considered:
- Consume and re-add each entry. This changes history, purchase dates and prices, and the
  issue rules it out.
- Make `stock` editable through `entity_update`. That is `full` only, bypasses Grocy's
  journal (no undo), and Grocy refuses it anyway.
- A separate read-level preview tool instead of `dry_run`. It would match the
  `workflow_*_preview` pattern, but it adds a third tool. The issue asks for `dry_run`, and a
  token that can only read can already audit with `stock_entries`.
- A new `stock_entries_all` read tool. Extending `stock_entries` keeps one tool for one
  concept and stays backward compatible.

## Risks / Trade-offs

- [Grocy's PUT is a full overwrite, so a consume that lands between our read and our PUT
  could be overwritten with the old amount] -> re-read and compare immediately before each
  PUT, keep the window to one round trip, and say in the description that the entry is
  re-checked. This is documented as a known limit.
- [Points to confirm against Grocy 4.7.1: the PUT body fields, that left-out fields are
  nulled, that `opened_date` is kept on an edit, the journal rows and transaction id, that
  undo restores the old values, the default due-date rule for 0 and -1, and the
  `GET /stock/entry` shape] -> task 1 checks them in the devcontainer Grocy before the tools
  are written. The fake and this design are corrected first if Grocy differs. If undo is not
  possible, the access level changes as described above.
- [Fixing the fake's default due date may change existing tests that expect `2999-12-31`]
  -> those tests are updated in the same task to the Grocy behaviour.
- [An audit of hundreds of entries exceeds the default hourly write limit] -> documented;
  the operator chooses the limit, and `unchanged` items make re-running safe.

# Design

## Context

Stock write tools live in `src/pv_grocy/writes/stock.py` and send their changes through
`writer()` (`grocy_write.py`). Stock read tools live in `src/pv_grocy/tools/stock.py` and use
`grocy()`. Batch tools live in `src/pv_grocy/writes/workflows.py`: they check every id
first, apply items in order and stop at the first failure (`_stopped`, `PartialWrite`), and
each item counts once (`write_cost`).

### Grocy 4.7.1, as checked (task 1.1)

The maintainer checked these points against the demo Grocy 4.7.1
(`lscr.io/linuxserver/grocy:4.7.1`, DB version 257) through the API and in Grocy's source
(`StockApiController::EditStockEntry`, `StockService::EditStockEntry` / `UndoTransaction` /
`CompactStockEntries`, migration `0178.sql`); see the issue comment of 2026-12-08.

- `GET /stock/entry/{id}`: one `stock` row: `id, product_id, amount, best_before_date,
  purchased_date, stock_id, price, open (0/1), opened_date, row_created_timestamp,
  location_id, shopping_location_id, note`. **An unknown id answers `200` with body
  `null`**, not 400.
- `PUT /stock/entry/{id}`: an unknown id answers `400 Stock does not exist`. `amount` is
  required (400 without it). `open` must be in the body as a JSON bool; leaving it out gives
  a 500. `purchased_date` is read without a check, so it is always sent. **Every field left
  out is stored as null** (`best_before_date`, `price`, `location_id`,
  `shopping_location_id`, `note`), so the PUT must carry the whole entry.
- A date that is not a real ISO date (`2027-02-30`) is accepted with 200 and stored as
  `null`: the entry loses its due date. pv-grocy checks dates itself.
- `opened_date` is kept when `open` stays true, set to today when `open` goes false to true,
  and cleared when `open` goes to false. Sending `open` back unchanged keeps it.
- The PUT writes a `stock-edit-old` and a `stock-edit-new` journal row with one
  `transaction_id` and answers with those two rows. The `stock-edit-old` row is saved
  before the update, so a PUT that fails later leaves an orphan journal row (the entry is
  unchanged). A complete body avoids this.
- `POST /stock/transactions/{tx}/undo` (204) restores amount, due date, purchase date,
  price, location, open/opened_date and note from the `stock-edit-old` row. It does not
  restore `shopping_location_id`; the tools never change the store.
- **Compaction.** After every edit Grocy runs `CompactStockEntries` for the product. It
  merges all entries that are now identical in due date, purchase date, price, open,
  opened_date, location, store and note (`IFNULL(note, '')`, so an empty note equals no
  note), whose `stock_id` does not start with `x` and that have no non-empty value for a
  stock userfield (`userfield_values.object_id` = the entry's `stock_id`; corrected in
  review of #35, an earlier draft said "no stock userfields defined"). It keeps the highest id with the summed amount and deletes the
  others. The total amount is preserved, but undoing that edit then fails
  (`400 Booking does not exist or was already undone`).
- Adding stock without a `best_before_date` books Grocy's today plus the product's
  `default_best_before_days`: 0 gives today, 5 gives today+5, -1 gives `2999-12-31`.
- `GET /objects/stock` takes `best_before_date>=…`, `best_before_date<=…`, `location_id=…`
  and `order=best_before_date:asc`. `limit`/`offset` work, but no total count is returned.
- `PUT /objects/stock/{id}` answers `400 Entity does not exist or is not exposed`.

## Goals / Non-Goals

**Goals:**
- Change one entry's due date and/or note without touching amount, location, opened state,
  purchase date, price or store, with a journal record that `stock_undo` reverts unless
  Grocy merged the entry.
- Batch the same edit for an audit, with a dry run, ADR-0003 batch semantics and no change
  made twice.
- Say before and after an edit whether Grocy merges entries, and that such an edit cannot
  be undone.
- List entries across all products with due date and location filters, paged.
- Say in tool descriptions what due date Grocy books when none is given.

**Non-Goals:**
- Editing amount, location, price, store or opened state of an entry.
- Rewriting stock through consume and re-add.
- Preventing Grocy's compaction (the maintainer chose to allow merges).
- Changing the due date `stock_add` books by default (Grocy decides it; we only describe it).
- Guessing due dates. Any suggestion of a corrected date comes from the client, not from
  pv-grocy.

## Decisions

- **Modules touched:** `src/pv_grocy/writes/stock.py` (both new tools, because they are stock
  bookings; the batch tool reuses `_stopped`/`STOP_NOTE` from `writes/workflows.py`),
  `src/pv_grocy/tools/stock.py` (`stock_entries`), and the descriptions in `writes/stock.py`
  and `writes/workflows.py`. `tools/` still imports nothing from `grocy_write` or `writes`.
- **Access level: `full`** (maintainer decision, Option B). An edit that makes the entry
  identical to another entry of the product is merged by Grocy and cannot be undone, which
  is outside `write`'s "reversible or easily redone". Both tools are `full` with the
  `DESTROYS` annotation, and their descriptions carry `NO_UNDO` for the merge case and
  `WRITE_NOTE`. ADR-0002 is changed first (`full` 8 -> 10).
- **Read, then write the whole entry:** `stock_entry_update` reads `GET /stock/entry/{id}`
  (`null` = no such entry) and sends back `amount`, `open` (as a JSON bool), `location_id`,
  `shopping_location_id`, `price`, `purchased_date`, `best_before_date` and `note`. Only the
  requested fields differ from the values read. Amount and price are sent back as read, so
  floats round-trip unchanged.
- **Arguments (`stock_entry_update`):** `entry_id` (int, from `stock_entries`),
  `best_before_date` (`YYYY-MM-DD` or `"never"`, mapped to `2999-12-31`; checked as a real
  calendar date, because Grocy would store an invalid one as null) and `note` (`Text`, where
  `""` clears it and is sent as null). At least one must be given. The result is
  `{entry_id, product: {id, name}, before: {best_before_date, note}, after: {...},
  unchanged_fields: {amount, location, opened, purchased_date, price}, transaction_id,
  undoable, merged_into}`. If the requested values equal the current ones, nothing is sent
  and the result says `unchanged: true`. Per ADR-0003 an entry is referenced by id only.
- **Concurrent change guard:** just before each PUT the entry is read again and compared
  with the first read in every field the PUT sends back, and `opened_date`. If any differ,
  the call fails ("entry changed since it was checked; read it again") and nothing is sent.
  Grocy has no conditional update, so a window of one round trip remains.
- **Merge prediction and report:** before the PUT, the product's other entries are read
  (`GET /objects/stock?query[]=product_id=…`). An entry merges with the edited one when, after
  the edit, all of due date, purchase date, price, open, opened_date, location, store and note
  are equal (an empty note counts as none), neither `stock_id` starts with `x`, and neither
  entry has a non-empty stock userfield value. Values are read with
  `GET /userfields/stock/{stock_id}` per entry, only when a userfield is defined for `stock`
  (`GET /objects/userfields?query[]=entity=stock`).
  After the PUT the entry is read again: if it is gone (`null`) or its amount grew, Grocy
  merged it. `merged_into` is then `{id, amount}` of the remaining entry (the highest id of
  the group) and `undoable` is false; otherwise `merged_into` is null and `undoable` true.
  The after-check is the truth; the prediction only feeds the dry run.
- **Batch (`stock_entries_bulk_update`):** `updates: [{entry_id, best_before_date}]`, 1 to
  `BATCH_MAX` (50) items. A batch that names the same `entry_id` twice is refused. `dry_run`
  defaults to false. Notes are not part of the batch; it is for due dates. Steps:
  1. Read every entry before any write. An unknown id fails the whole call with nothing
     written.
  2. With `dry_run`, simulate the items in order on the products' entries and return per
     item `{entry_id, product, from, to, status}` with status `would_change`, `would_merge`
     (with `merge_with`), `unchanged`, or `would_fail` (with the reason, when an earlier item
     would merge this entry away). Nothing is sent.
  3. Otherwise apply in order, each with the same read, compare, PUT and after-check as the
     single tool. Items already at the target date get `unchanged` and are not sent. An
     entry that an earlier item merged away reads as `null`, and that item fails. On the
     first failure it raises `PartialWrite` naming the applied items (with their
     `transaction_id`s and any `merged_into`), the failed item (failed, or may or may not
     have been applied) and the items not tried.
  `write_cost` is the number of items for an apply, and 1 for a dry run, so a 50-item
  preview does not use 50 of the hourly budget.
- **`stock_entries` across products:** `product` becomes optional. New optional arguments:
  `location` (id or exact name), `due_from` and `due_to` (inclusive `YYYY-MM-DD`). With
  `product` the tool reads `/stock/products/{id}/entries` as today and filters in memory.
  Without it, the tool reads `GET /objects/stock` with `query[]` filters
  (`best_before_date>=…`, `best_before_date<=…`, `location_id=…`, `amount>0`), sorts by
  `(best_before_date, id)` and pages in memory with `paged()`, so `total` stays. Every entry
  gains `product_id`, `product` (name) and `unit` (stock unit). Existing keys stay.
  `due_from` after `due_to` is an input error. The description states the default page
  size, `PAGING_NOTE`, that never-expiring entries have `2999-12-31` (so `due_to` leaves them
  out), and that entry ids are for `stock_entry_update`, the batch tool and `print_label`.
- **Due-date default on intake:** descriptions of `stock_add`, `stock_inventory` and
  `workflow_stock_intake_apply` say that without `best_before_date` Grocy books today plus
  the product's `default_best_before_days` (0 = today, -1 = never), and point to
  `stock_entry_update` for fixing booked entries. Results are unchanged. The fake's `add`
  applies the product's `default_best_before_days` the same way instead of always booking
  `2999-12-31`.
- **The fake** copies everything listed under "Grocy 4.7.1, as checked": `null` for an
  unknown entry, nulling of left-out fields, 500 without `open` or `purchased_date`, the
  `stock-edit-old` row written before the update, `opened_date` rules, compaction after an
  edit, undo restoring every field but the store (and failing for a merged entry), the
  default due date, and `PUT /objects/stock` refused.
- **Audit and logging:** both tools go through the existing audit line. `note` is logged by
  length only; ids, `best_before_date` and `dry_run` are logged as given. No new log lines.
- **Limits:** batch max `BATCH_MAX` (50). The issue asked for 100; 50 matches the other batch
  tools, and the hourly limit is the operator's `max_writes_per_hour`. `stock_entries` keeps
  `LIMIT_DEFAULT` (50) and `LIMIT_MAX` (200).

Alternatives considered:
- Refuse an edit that would merge (Option A) and keep the tools at `write`. The maintainer
  chose Option B: an audit often sets the same date as a sibling bought the same day, and
  the merge loses no amount.
- Consume and re-add each entry. This changes history, purchase dates and prices, and the
  issue rules it out.
- Make `stock` editable through `entity_update`. Grocy refuses it.
- A separate read-level preview tool instead of `dry_run`. It adds a third tool; the issue
  asks for `dry_run`.
- A new `stock_entries_all` read tool. Extending `stock_entries` keeps one tool for one
  concept and stays backward compatible.

## Risks / Trade-offs

- [Grocy's PUT is a full overwrite, so a consume that lands between our read and our PUT
  could be overwritten with the old amount] -> re-read and compare every field immediately
  before each PUT, keeping the window to one round trip. Documented as a known limit.
- [A merged edit cannot be undone] -> `full` level only; the dry run predicts merges; the
  result reports `merged_into` and `undoable: false`; the descriptions say so.
- [The merge prediction can miss a case (for example userfield values)] -> the after-check
  reads the entry and reports what Grocy actually did.
- [Fixing the fake's default due date may change existing tests that expect `2999-12-31`]
  -> those tests are updated in the same task to the Grocy behaviour.
- [An audit of hundreds of entries exceeds the default hourly write limit] -> documented;
  the operator chooses the limit, and `unchanged` items make re-running safe.

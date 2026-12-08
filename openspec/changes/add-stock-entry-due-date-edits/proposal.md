# Proposal

## Why

This implements GitHub issue #34. Stock entries can carry wrong due dates. In Grocy, a product
whose `default_best_before_days` is 0 gets "today" as the due date when stock is added
without one, so shelf-stable stock looks overdue right after it is bought, and Grocy's
overdue reports stop being useful. Fixing the product default (`catalog_update`) does not
change stock that is already booked. pv-grocy currently has no way to change a booked
entry's due date: `stock` is not editable through the generic entity tools, and
`stock_inventory`, `stock_consume` and `stock_add` change amounts and history.

Grocy 4.7 has `PUT /stock/entry/{entryId}`, which edits one stock entry in place and
records the edit in the stock journal. pv-grocy does not expose it yet. Auditing due dates
also takes one `stock_entries` call per product today.

## What Changes

- **New write tool `stock_entry_update`** (`full` level). It takes one stock entry by id and
  sets its due date (a `YYYY-MM-DD` date, or `"never"` for Grocy's never-expires date
  `2999-12-31`) and/or its note. It keeps amount, location, opened state, purchase date,
  price and store unchanged by sending each one back as it was. It returns the entry before
  and after the edit, and the journal `transaction_id` that `stock_undo` reverts.
- **Merges are allowed and reported.** After every edit Grocy merges entries of the product
  that have become identical (same due date, purchase date, price, opened state, location,
  store and note) into the one with the highest id, and deletes the others. Such an edit
  cannot be undone. The tools predict a merge before the PUT, check after it, and report
  `merged_into` (the entry that remains, with its amount) and `undoable: false`. Their
  descriptions say so.
- **New write tool `stock_entries_bulk_update`** (`full` level). It sets due dates on up to
  50 stock entries (`BATCH_MAX`, as the other batch tools) by id, with `dry_run` to preview
  the changes without writing. Every id is checked before the first write, and items are
  applied in order. On the first failure it stops and reports what was applied, what failed
  and what was not tried. An entry that already has the requested date is reported
  `unchanged` and not sent, so running a batch again after a partial failure changes nothing
  twice. The dry run reports each item as `would_change`, `would_merge` (naming the entry),
  `unchanged`, or `would_fail` when an earlier item would merge it away. Each applied item
  counts against the token's hourly write limit; a dry run counts once.
- **`stock_entries` lists across products** (read, backward compatible). `product` becomes
  optional and three filters are added: `location`, `due_from` and `due_to`. Without
  `product` the tool lists every stock entry, oldest due first, with product id and name, so
  an audit can page through the whole inventory. Calls that give `product` return the same
  result as before, plus the new per-entry product fields.
- **Clearer due-date defaults on intake** (no behaviour change). `stock_add`,
  `stock_inventory` and `workflow_stock_intake_apply` describe what Grocy does when the due
  date is left out: the product's `default_best_before_days` from today (0 = today, -1 =
  never). The fake Grocy, which currently gives such stock "never", is fixed to match Grocy.
- **Adds two write tools, both at the `full` level**, because an edit that merges entries
  cannot be undone. ADR-0002 is updated first: `write` stays at 37, `full` grows from 8 to
  10 and the total from 77 to 79. No tool changes level, and `entities.py` is unchanged.
- Not included: editing amount, location, price or opened state of an entry (other stock
  tools cover those), and any consume-and-re-add workaround. The `link_id` argument the issue
  suggests is not a pv-grocy concept: calls are authorised by the bearer token.

## Capabilities

### New Capabilities
- `stock-writes`: tools that change booked stock. It starts with editing a stock entry's
  due date and note, alone or in a batch, and with stating what due date an intake books
  when none is given.

### Modified Capabilities
- `stock-reads`: adds a requirement for listing stock entries across all products with due
  date and location filters. The existing price-history requirements are unchanged.

## Impact

- Code: `src/pv_grocy/writes/stock.py` (two new tools; descriptions of `stock_add` and
  `stock_inventory`), `src/pv_grocy/writes/workflows.py` (description of
  `workflow_stock_intake_apply`), `src/pv_grocy/tools/stock.py` (`stock_entries` filters).
  No change to `grocy.py`, `grocy_write.py` (it already has `put`), `entities.py` or
  `server.py`.
- Grocy API: `GET /stock/entry/{entryId}` (read), `PUT /stock/entry/{entryId}` (write),
  `GET /objects/stock` with `query[]` filters (read), `GET /objects/userfields` (read, for
  the merge rule).
- Tests: `tests/fakegrocy.py` (entry GET/PUT with journal rows, compaction and undo; default
  due date from the product), `tests/test_tools_write.py`, `tests/test_tools_read.py`,
  `tests/test_live.py`, `tests/snapshots/tools.json` (updated on purpose).
- Docs: `docs/adr/0002-opt-in-writes.md` (full list 8 -> 10), `docs/design.md` and
  `README.md` (tool counts and stock row), `CHANGELOG.md` (Unreleased).

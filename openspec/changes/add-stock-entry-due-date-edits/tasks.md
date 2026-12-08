# Tasks

## 1. Confirm Grocy's behaviour and update ADR-0002

- [x] 1.1 Against Grocy 4.7.1 (the devcontainer image), check and write down in `design.md`:
  the `GET /stock/entry/{id}` shape; which `PUT /stock/entry/{id}` body fields are required,
  and that left-out fields are nulled; whether `opened_date` is kept; the journal rows and
  `transaction_id` the PUT returns; whether `POST /stock/transactions/{id}/undo` restores the
  old values; the default due date booked for `default_best_before_days` 0 and -1; and that
  `GET /objects/stock` takes `best_before_date>=`/`<=` and `location_id=` filters. Checked by
  the maintainer on the issue; compaction found, and the maintainer moved both tools to
  `full` (Option B). Proposal, design, specs and tasks updated to match
- [x] 1.2 Add `stock_entry_update` and `stock_entries_bulk_update` to the `full` list in
  `docs/adr/0002-opt-in-writes.md` (8 -> 10) and verify `tests/test_repo_policy.py` fails
  until the tools exist

## 2. Fake Grocy

- [x] 2.1 Write tests in `tests/test_tools_write.py` (through the clients) for the fake:
  `GET /stock/entry/{id}` (`null` for an unknown id); `PUT /stock/entry/{id}` overwriting
  every field and nulling left-out ones, 400 for an unknown id or without `amount`, 500
  without `open` (leaving an orphan `stock-edit-old` row), `opened_date` kept; a
  `stock-edit-old`/`stock-edit-new` journal pair with one `transaction_id`; compaction of
  identical entries after an edit; undo restoring the old values but not the store, and
  failing for a merged entry; `PUT /objects/stock/{id}` refused; and an add without a due
  date booking today plus `default_best_before_days` (0 = today, -1 = `2999-12-31`)
- [x] 2.2 Implement those routes and the default due date in `tests/fakegrocy.py` as
  confirmed in 1.1, update any existing test that relied on `2999-12-31` as the default, and
  verify the 2.1 tests and the full suite pass

## 3. `stock_entries` across products

- [x] 3.1 Write tests in `tests/test_tools_read.py` for every scenario of the
  `stock-reads` delta (audit by due date, location, one product as before, paging, range the
  wrong way round)
- [x] 3.2 Extend `stock_entries` in `src/pv_grocy/tools/stock.py` (optional `product`,
  `location`, `due_from`, `due_to`; product id, name and unit per entry; description with
  page size, `PAGING_NOTE`, `2999-12-31` and the edit tools) and verify the 3.1 tests and
  the existing `stock_entries` tests pass

## 4. `stock_entry_update`

- [x] 4.1 Write tests in `tests/test_tools_write.py` for every `stock_entry_update` scenario,
  the merge requirement and the re-check requirement in the `stock-writes` delta: fix a date
  and keep amount, location, opened state, purchase date, price and store; `never`; undo;
  unknown entry; invalid dates; nothing to change; already at that date; read and write
  tokens; merge with a sibling; consumed and price changed in between. Also check that the
  audit line records `note` by length only
- [x] 4.2 Implement `stock_entry_update` in `src/pv_grocy/writes/stock.py` (read, the
  product's entries, re-check, full-body PUT through `writer().put`, after-check) at `full` with
  `DESTROYS`, a description carrying `UNDO_HINT`, `NO_UNDO` for merges and `WRITE_NOTE`, and
  verify the 4.1 tests pass

## 5. `stock_entries_bulk_update`

- [x] 5.1 Write tests for every batch scenario in the `stock-writes` delta: dry run, dry run
  predicting a merge, dry run counting once, apply, second item times out (one PUT sent for
  it, none for the third), run again after a partial failure, entry merged away by an
  earlier item, unknown id, 51 items and a duplicate id, plus write-limit counting per item
- [x] 5.2 Implement `stock_entries_bulk_update` in `src/pv_grocy/writes/stock.py`, reusing
  the batch stop/report helper from `writes/workflows.py`, with `write_cost` = number of
  items (1 for a dry run) and a description stating the cap, `STOP_NOTE`, the merge note and
  `WRITE_NOTE`, and verify the 5.1 tests pass

## 6. Intake descriptions

- [ ] 6.1 Write a test that `stock_add` without `best_before_date` sends none and the fake
  books today for a product with `default_best_before_days` 0, and a test that the
  descriptions of `stock_add`, `stock_inventory` and `workflow_stock_intake_apply` mention
  `default_best_before_days` and `stock_entry_update`
- [ ] 6.2 Update those three descriptions and verify the 6.1 tests pass

## 7. Surface, docs and changelog

- [ ] 7.1 Update `tests/snapshots/tools.json` on purpose with
  `PV_GROCY_UPDATE_SNAPSHOT=1 uv run pytest tests/test_repo_policy.py`. Check that the diff
  adds only the two new tools and changes only the `stock_entries`, `stock_add`,
  `stock_inventory` and `workflow_stock_intake_apply` entries, and verify the snapshot test
  passes without the variable
- [ ] 7.2 Update the tool counts in `docs/design.md` and `README.md` (79 tools: 32 read, 37
  `write`, 10 `full`) and the README stock row
- [ ] 7.3 Add `stock_entries` without `product` to `test_every_read_tool_works`, and an
  entry edit with undo and a batch dry run to `test_stock_round_trip_with_undo`, in
  `tests/test_live.py`. Verify they are collected (they run only against a live Grocy)
- [ ] 7.4 Add `Unreleased` entries to `CHANGELOG.md`: the two new tools, `stock_entries`
  across products with filters, the clearer intake descriptions, and the new tool counts

## 8. Checks

- [ ] 8.1 Run `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run mypy` and `openspec validate --all --strict`; all pass

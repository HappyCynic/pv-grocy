# stock-writes Specification

## Purpose
Tools that change booked stock in Grocy. The capability starts with editing a stock entry's
due date and note, alone or in a batch, and with stating what due date an intake books when
none is given.

## Requirements

### Requirement: Edit one stock entry's due date or note
The server SHALL provide a write tool `stock_entry_update` at the `full` access level. It
SHALL take `entry_id` (an existing stock entry id) and at least one of `best_before_date`
(`YYYY-MM-DD`, or `never` for Grocy's never-expires date `2999-12-31`) and `note` (an empty
string clears it). It SHALL read the entry with `GET /stock/entry/{entryId}`, treat a `null`
answer as no such entry, and send one `PUT /stock/entry/{entryId}` through the write client.
That PUT SHALL repeat the entry's current amount, location, store, opened state (as a JSON
bool), purchase date and price, and change only the requested fields. The result SHALL hold
the entry's values before and after the edit and the journal `transaction_id`. Its
description SHALL say that `stock_undo` reverts an edit that did not merge, that a merged
edit cannot be undone, and SHALL include the untrusted-content note every write tool carries.

#### Scenario: Fix a due date
- **WHEN** a `full` token calls `stock_entry_update` with the id of an entry of 2 units,
  opened, in the pantry, due `2026-10-22`, and `best_before_date` `2027-06-30`
- **THEN** the entry is due `2027-06-30` and still holds 2 units, opened, in the pantry, with
  the same purchase date, price and store, and the result shows before `2026-10-22`, after
  `2027-06-30` and a `transaction_id`

#### Scenario: Never expires
- **WHEN** `stock_entry_update` is called with `best_before_date` `never`
- **THEN** the entry's due date becomes `2999-12-31`

#### Scenario: Undo the edit
- **WHEN** `stock_undo` is called with the `transaction_id` that `stock_entry_update`
  returned for an edit that did not merge
- **THEN** the entry has its previous due date and note again

#### Scenario: Unknown entry
- **WHEN** `stock_entry_update` is called with an entry id that does not exist
- **THEN** the call fails naming the id, and no PUT is sent

#### Scenario: Invalid date
- **WHEN** `stock_entry_update` is called with `best_before_date` `2027-02-30` or `30.06.2027`
- **THEN** the call fails as an input error and nothing is sent to Grocy

#### Scenario: Nothing to change
- **WHEN** `stock_entry_update` is called with neither `best_before_date` nor `note`
- **THEN** the call fails as an input error and nothing is sent to Grocy

#### Scenario: Already at that date
- **WHEN** `stock_entry_update` sets the date the entry already has and gives no note
- **THEN** no PUT is sent and the result says the entry is unchanged

#### Scenario: Write token
- **WHEN** a `read` or `write` token calls `stock_entry_update`
- **THEN** the call fails exactly as for an unknown tool and no request reaches Grocy

### Requirement: Entry edits that merge entries are reported
When an edit by `stock_entry_update` or `stock_entries_bulk_update` makes the entry
identical to another entry of the same product (due date, purchase date, price, opened
state, opened date, location, store and note, where an empty note equals no note), Grocy
merges them, unless either entry's `stock_id` starts with `x` or either entry has a
non-empty value for a stock userfield. The tools SHALL NOT refuse
such an edit. After each PUT they SHALL read the entry again and, if Grocy merged it, report
`merged_into` with the id and amount of the entry that remains and `undoable` false. An
edit that did not merge SHALL report `undoable` true and its `transaction_id`.

#### Scenario: Edit merges with a sibling
- **WHEN** entry A (2 units) of a product gets the due date of entry B (3 units, higher id),
  and both have the same purchase date, price, location, store, note and opened state
- **THEN** the edit is applied, the result reports `merged_into` B with 5 units and
  `undoable` false, and the product's total amount is unchanged

#### Scenario: Stock userfield defined, no values
- **WHEN** a userfield is defined for `stock` but neither entry has a value for it, and entry
  A gets the due date of the otherwise identical entry B
- **THEN** a dry run reports `would_merge` and the edit reports `merged_into` B

#### Scenario: Entry with a stock userfield value
- **WHEN** entry B has a non-empty value for a stock userfield and entry A gets B's due date
- **THEN** a dry run reports `would_change` and the edit is applied without a merge, with
  `undoable` true

### Requirement: Entry edits re-check the entry before writing
Immediately before each PUT, `stock_entry_update` and `stock_entries_bulk_update` SHALL read
the entry again. If any field the PUT sends back (amount, location, store, opened state,
opened date, purchase date, price, due date or note) differs from the values read first, the
call SHALL fail without sending the PUT and SHALL tell the caller to read the entry again.

#### Scenario: Consumed in between
- **WHEN** the entry's amount changes between the first read and the PUT
- **THEN** the call fails saying the entry changed, and no PUT is sent

#### Scenario: Price changed in between
- **WHEN** the entry's price changes between the first read and the PUT
- **THEN** the call fails saying the entry changed, and no PUT is sent

### Requirement: Batch due-date edits
The server SHALL provide a write tool `stock_entries_bulk_update` at the `full` access
level. It SHALL take `updates`, a list of 1 to 50 `{entry_id, best_before_date}` items with
distinct entry ids, and `dry_run` (default false). An apply SHALL count each item once
against the token's hourly write limit; a dry run SHALL count once. It SHALL read every
entry before the first write and fail with nothing written if any id does not exist. With
`dry_run` it SHALL send no write and SHALL return, per item, the product, the current and
the requested date, and a status: `would_change`, `would_merge` (naming the entry it would
merge with), `unchanged`, or `would_fail` when an earlier item would merge the entry away.
Otherwise it SHALL apply the items in order with the same read, compare, PUT and merge check
as `stock_entry_update`, and SHALL skip and report as `unchanged` any item whose entry
already has the requested date. On the first failure, including an entry that an earlier
item merged away, it SHALL stop and report which items were applied (with their
`transaction_id`s), which item failed and whether it may have been applied, and which items
were not tried. Its description SHALL state the cap of 50, the stop-at-first-failure
behaviour, that a merged edit cannot be undone, that before sending a batch again the items
whose `merged_into` names another entry must be dropped or pointed at that entry, and the
untrusted-content note.

#### Scenario: Dry run
- **WHEN** `stock_entries_bulk_update` is called with `dry_run` true for three entries, one
  of which already has the requested date
- **THEN** no write reaches Grocy, and the result lists two items that would change and one
  unchanged, each with its current and requested date

#### Scenario: Dry run predicts a merge
- **WHEN** a dry run sets entry B to the due date of an otherwise identical entry A of the
  same product with a lower id, and a later item names A
- **THEN** the first item is `would_merge` naming A, and the later item is `would_fail`,
  because Grocy keeps B and deletes A

#### Scenario: Dry run counts once
- **WHEN** a token with a limit of 3 writes per hour sends a dry run of 10 items
- **THEN** the call succeeds and uses one write of the limit

#### Scenario: Apply a batch
- **WHEN** `stock_entries_bulk_update` is called for three entries with new dates
- **THEN** each entry gets its new date with its amount, location and opened state unchanged,
  and the result lists three applied items, each with a `transaction_id`

#### Scenario: Second item times out
- **WHEN** a batch of three is applied and Grocy does not answer the second PUT
- **THEN** the call reports one applied, the second may or may not have been applied, and the
  third not tried. The second PUT was sent once and the third was never sent

#### Scenario: Run again after a partial failure
- **WHEN** the same batch is sent again after the first item was applied
- **THEN** the first item is reported `unchanged` and no PUT is sent for it

#### Scenario: Entry merged away by an earlier item
- **WHEN** a batch first sets entry B to a date that merges entry A (lower id) into it, and a
  later item names A
- **THEN** the first item is applied with `merged_into` B, and the call stops at the later
  item, reporting that entry A no longer exists

#### Scenario: Run again after a merge
- **WHEN** that batch is sent again unchanged, with or without `dry_run`
- **THEN** the call fails naming entry A and nothing is sent; without the item naming A it
  reports the first item `unchanged`

#### Scenario: Unknown id in the batch
- **WHEN** one of the batch's entry ids does not exist
- **THEN** the call fails naming that id, and no PUT is sent for any item

#### Scenario: Too many items
- **WHEN** `stock_entries_bulk_update` is called with 51 items, or with one entry id twice
- **THEN** the call fails as an input error and nothing is sent to Grocy

### Requirement: Default due date on intake is stated
The descriptions of `stock_add`, `stock_inventory` and `workflow_stock_intake_apply` SHALL
state that, without `best_before_date`, Grocy books today plus the product's
`default_best_before_days` (0 gives today, -1 gives never), and that `stock_entry_update`
changes the due date of stock already booked. The tools SHALL keep leaving the default to
Grocy and SHALL NOT send a due date that the caller did not give.

#### Scenario: Product with a default of 0 days
- **WHEN** `stock_add` is called without `best_before_date` for a product whose
  `default_best_before_days` is 0
- **THEN** the request to Grocy carries no `best_before_date`, and the new entry is due today

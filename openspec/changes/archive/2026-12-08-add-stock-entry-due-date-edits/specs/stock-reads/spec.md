# Spec Delta

## ADDED Requirements

### Requirement: Stock entries across products
`stock_entries` SHALL take `product` as optional, together with optional `location` (an
existing id or an exact name), `due_from` and `due_to` (inclusive `YYYY-MM-DD`). Without
`product` it SHALL list the stock entries of every product, read with
`GET /objects/stock`. With `product` it SHALL list that product's entries as before. In both
cases it SHALL apply the filters, order by due date and then entry id, and give every entry
its id, product id, product name, stock unit, amount, due date, purchase date, location,
opened state, price and note. It SHALL page with `limit` (default 50, at most 200),
`offset`, `total` and `next_offset`, and its description SHALL state the page size and how
to page, and that never-expiring entries are due `2999-12-31`. It SHALL send no write and
no print request to Grocy.

#### Scenario: Audit by due date
- **WHEN** a `read` token calls `stock_entries` without `product` and with `due_to`
  `2026-12-31`
- **THEN** the result lists entries of several products due on or before `2026-12-31`,
  oldest due first, each with entry id, product name, location and opened state, and no
  entry due `2999-12-31`

#### Scenario: Filter by location
- **WHEN** `stock_entries` is called without `product` and with the exact name of a location
- **THEN** only entries stored there are listed

#### Scenario: One product as before
- **WHEN** `stock_entries` is called with `product` only
- **THEN** it lists that product's entries with the same fields as before plus product id,
  product name and unit

#### Scenario: Pages across products
- **WHEN** `stock_entries` is called without `product` and with `limit` 2 while three
  entries are in stock
- **THEN** two entries are returned, `total` is 3 and `next_offset` is 2

#### Scenario: Range the wrong way round
- **WHEN** `stock_entries` is called with `due_from` after `due_to`
- **THEN** the call fails as an input error and nothing is read from Grocy

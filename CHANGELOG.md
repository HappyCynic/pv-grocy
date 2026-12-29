# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). GitHub Releases link the container image for
each version.

## [Unreleased]

## [0.2.3] - 2026-12-29

Maintenance release: dependency updates only, no change in behaviour.

### Changed

- uvicorn 0.55.0 → 0.56.0 (new opt-in `--limit-connection-max-age`; HTTP/2 responses are
  no longer truncated on shutdown; `--uds` path removed on exit only when it is a socket)
  (#46).
- Dev: ruff 0.17.6 → 0.17.7 (#45).

### Security

- `pip-audit` of the locked dependencies: no known vulnerabilities.

## [0.2.2] - 2026-12-22

Maintenance release: dependency updates only, no change in behaviour.

### Changed

- Dev: types-pyyaml 6.0.12.20261122 → 6.0.12.20261206 (#43).
- Dev container: docker-outside-of-docker feature 1.10.3 → 1.11.0 (#41).

### Security

- `pip-audit` of the locked dependencies: no known vulnerabilities.

## [0.2.1] - 2026-12-15

Maintenance release: dependency updates only, no change in behaviour.

### Changed

- httpx 0.28.1 → 0.29.0 (minimum Python 3.10; exposes `FunctionAuth`).
- uvicorn 0.54.0 → 0.55.0 (drops Python 3.10; no more ~40 ms keep-alive delay with
  `--workers` or `--reload` on asyncio; access logs show the raw request path; stricter
  request and WebSocket handshake handling).
- CI: astral-sh/setup-uv 10.3.3 → 10.4.0 (#31).

### Security

- `pip-audit` of the locked dependencies: no known vulnerabilities.

## [0.2.0] - 2026-12-08

### Added

- `stock_entry_update` (`full` access): change one stock entry's due date (or set it to
  never expire) and/or its note, keeping its amount, location, opened state, purchase date,
  price and store. The result shows the values before and after and a `transaction_id` for
  `stock_undo`. If the edit makes the entry identical to another entry of the same product,
  Grocy merges the two; the result then reports `merged_into` and that it cannot be undone.
- `stock_entries_bulk_update` (`full` access): set the due dates of up to 50 stock entries,
  with `dry_run` to preview each item (would change, would merge, unchanged, would fail).
  It stops at the first failure, and entries already at the requested date are skipped, so
  a batch can be sent again safely once items whose entry was merged into another are
  dropped. The preview predicts merges as Grocy does, including when stock userfields are
  defined. A dry run counts as one write against the hourly limit.

### Changed

- `stock_entries` no longer needs `product`: without it, it lists the entries of every
  product, so the whole inventory can be audited page by page. New filters `location`,
  `due_from` and `due_to`, and each entry now also has its product id, product name and
  stock unit. Calls that give `product` work as before.
- `stock_add`, `stock_inventory` and `workflow_stock_intake_apply` now say what due date
  Grocy books when none is given: today plus the product's `default_best_before_days`
  (0 means today, -1 means never).
- 79 tools: 32 read, 37 `write`, 10 `full`.

## [0.1.2] - 2026-12-08

Maintenance release: dependency updates only, no change in behaviour.

### Changed

- pyyaml 6.0.3 → 6.0.4 (fixes exponential merge-key expansion; built against libyaml
  0.2.6).
- Dev dependencies: ruff 0.17.5 → 0.17.6, types-pyyaml 6.0.12.20261113 →
  6.0.12.20261122.

### Security

- `pip-audit` of the locked dependencies: no known vulnerabilities.

## [0.1.1] - 2026-11-30

Maintenance release: dependency updates only, no change in behaviour.

### Changed

- Release workflow: a release published from GitHub's release form, such as the link in a
  maintenance pull request, now gets the container image notes added to it, instead of the
  workflow failing because the release already exists.

- Since 0.1.0 (merged Dependabot updates): container base image Python 3.14 → 3.15
  (`python:3.15-slim-trixie`), starlette 1.9.0 → 1.10.0, opentelemetry-api 1.45.1 →
  1.45.2; GitHub Actions, devcontainer and dev-dependency updates.
- Dev dependencies: ruff 0.17.4 → 0.17.5, pytest-asyncio 1.4.1.post1 → 1.5.0, types-pyyaml
  stubs.
- Devcontainer: `devcontainers/python` and `linuxserver/grocy` 4.7.1 image digests updated.
- Dependabot now runs on Monday mornings (America/Chicago), before the weekly maintenance
  run that folds its updates into one pull request.

### Security

- `pip-audit` of the locked dependencies: no known vulnerabilities. No open Dependabot
  alerts.

## [0.1.0] - 2026-10-20

### Added

- First version: an MCP server over a household's Grocy (tested with Grocy 4.7.1), serving
  stateless Streamable HTTP at `/mcp` with SHA-256-hashed bearer tokens.
- 32 read tools: stock (overview, due, product, entries, price history, search, barcode,
  journal), shopping lists, recipes (details, fulfillment, consume preview), meal plan,
  chores, tasks, batteries, equipment, generic entities and search, calendar summary and
  iCal, file download, workflow previews (receipt intake, shopping reconcile), system info.
- `stock_price_history`: a product's past purchase prices, newest first, with date, price
  per stock unit and store, plus the lowest, highest and most recent price over the whole
  history; pages with `limit` / `offset` / `next_offset`.
- Opt-in writes ([ADR-0002](docs/adr/0002-opt-in-writes.md)), off by default: deployment
  switch `PV_GROCY_WRITE=enabled` and per-token `access: read | write | full`, with an
  hourly write limit per token (default 60; batch items count each). 37 `write` tools for
  everyday changes (every stock change returns a `transaction_id` for `stock_undo`) and 8
  `full` tools for what cannot be undone.
- Safe Grocy client ([ADR-0003](docs/adr/0003-grocy-client-safety.md)): writes are never
  repeated once sent; names resolve exactly or not at all.
- `GET /healthz` (and `?deep=1`, which checks Grocy's version), a JSON audit line per tool
  call on stdout, and a hardened container image (non-root, read-only root filesystem).

[Unreleased]: https://github.com/HappyCynic/pv-grocy/compare/v0.2.3...HEAD
[0.2.3]: https://github.com/HappyCynic/pv-grocy/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/HappyCynic/pv-grocy/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/HappyCynic/pv-grocy/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/HappyCynic/pv-grocy/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/HappyCynic/pv-grocy/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/HappyCynic/pv-grocy/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/HappyCynic/pv-grocy/releases/tag/v0.1.0

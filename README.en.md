# Odoo 18 · Trading workflows and stock allocation

[简体中文](README.md) · [Docker and CLI](docs/run.md) · [Verification runs](https://github.com/pixelpapillon/odoo-portfolio/actions)

Three Community addons and an optional Sales/Inventory integration. The project covers transaction boundaries, query semantics, and an exact allocation policy with independently verifiable evidence.

## Estate Management

Accepting an offer records the winning offer and price and rejects competing offers. Scheduled visits remain active until sale or cancellation. A terminal property closes active visits in the same transaction, and cancellation also closes pending offers. Historical rows and completed visits remain available. Optional request IDs retain the result after a lost response. Company-wide scope is intersected with Odoo's active-company set.

The verification suite includes a two-transaction schedule where a booking commits while a cancellation holds an old PostgreSQL snapshot. A retry sees and closes the booking. Upgrade fixtures cover resolvable stale rows and contradictory sale evidence that requires review. [Lifecycle and migration policy](docs/estate-lifecycle.md) · [Original benchmark](docs/estate-analysis.md)

## Estate Desk

Upcoming, in-progress, and overdue viewings are separated by one server timestamp. The four queues, preview and drilldown share the server's query terms and current Odoo access rules. Compared with the original implementation, refresh uses one model request instead of five. In a matched query benchmark with 100,000 visits and 40,000 offers, the manager's median server time moved from 17.69 ms to 9.90 ms. Browser measurements are reported separately. [Query design](docs/owl-analysis.md) · [Browser metrics and reproduction](docs/performance.md)

## Allocation Workbench

For one SKU and integer units, the third policy first maximizes the number of entire orders fulfilled and then prefers the earliest due orders whenever that preserves the maximum. The order-size prefix provides a tight upper bound. Submission stores a canonical input snapshot, policy identifier, SHA-256 digest and results. A separate implementation checks both the digest and decision semantics. Legacy plans retain their original evidence coverage.

The supply-scenario panel reuses prepared order structures within a what-if comparison and reports which orders gain or lose units, including orders no longer filled in full. A stable request key retrieves an earlier result after inputs or approval status have changed. [Proof, stability and historical compatibility](docs/stock-analysis.md) · [Offline verifier](scripts/check_allocation_evidence.py) · [Supply scenario screenshot](screenshots/allocation-supply-scenario.png)

## Native Inventory integration

The optional `stock_allocation_native` addon imports confirmed Sales delivery moves for a manual-reservation, one-step warehouse. One approved plan can reserve stock once. The adapter re-reads existing moves, uses Odoo's native split and assign operations, and rolls back the entire attempt if any output differs from the approved quantity. The audit records the actual move lines. Release acts only on recorded, unchanged, unpicked reservations. [Installation and execution contract](docs/native-inventory.md)

## Run and review

```bash
python -m pip install playwright==1.56.0 pytest==8.4.2 hypothesis==6.142.0
python -m playwright install chromium
python -m pytest -q tests
python scripts/verify_mutations.py
./scripts/verify_container.sh --browser
```

The container workflow covers clean installation, upgrades with anomalous history, browser recovery after a lost response, native reservation and rollback, and English and Simplified Chinese interaction paths. It retains raw browser timing and verification logs. [GitHub Actions](https://github.com/pixelpapillon/odoo-portfolio/actions)

[LGPL-3.0](LICENSE) · [GPL-3.0 text](LICENSES/GPL-3.0.txt)

# Browser performance evidence

Three real Odoo interactions were recorded with Playwright, Chrome 158.0.8127.108, Odoo 18 Community and PostgreSQL 18 on the same Mac. The reference run uses commit `ee3bf72`, its standard demo fixture, and port 8093. It includes a small order batch and a single agent's usual work. The data-layer studies cover larger pools separately.

## Results

Each case warmed up for 4 rounds and recorded 12 rounds. Times are milliseconds from the actual DOM click to the first frame when the response is available and the target is ready, plus two animation frames. P95 is the nearest observed rank, so it equals the maximum with 12 measurements.

| Interaction | Local median / P95 | 100 ms artificial request latency median / P95 | Median requests | Median encoded response body |
| --- | ---: | ---: | ---: | ---: |
| Estate Desk refresh | 81.60 / 82.50 ms | 161.20 / 164.00 ms | 1 | 930 B |
| Estate Desk → native list | 77.60 / 82.10 ms | 278.15 / 296.60 ms | 3 | 7,848 B |
| Stock Allocation preview refresh | 80.20 / 80.60 ms | 162.00 / 164.90 ms | 1 | 2,032 B |

The Estate Desk and Allocation Workbench refresh each use one model request. Native navigation also loads view metadata, queries the model and may request role or icon data. Its multi-request chain is easier to see under artificial latency. The local baseline and refactored Estate Desk each measured about 82 ms from click to ready on a separate large fixture. The decrease from 5 to 1 requests and from 6 to 4 data-level SQL statements is a measured architectural improvement. Browser results provide no basis for a local speed-up claim. [Estate Desk query comparison](owl-analysis.md)

Median response transfer was 1,230 B for Estate Desk refresh, 8,748 B for native drill, and 2,332 B for stock preview. These are Chromium `PerformanceResourceTiming` measurements for same-origin `/web/` requests completed in the capture window, excluding request bodies and resources served before the click. When Chrome satisfies a request from its cache, its transfer bytes may be zero while a resource entry remains. Raw JSON output includes paths, transfer bytes, encoded body bytes, decoded body bytes, and the Playwright harness duration for every sample.

Chrome's `performance.memory.usedJSHeapSize` returned approximately 23.8 MB, 40.3 MB, and 23.8 MB respectively for the local run's median observed values. The estimates include active web client code and are sensitive to garbage collection, cache reuse and renderer behavior. They measure JS heap rather than operating-system resident set size. Browser, renderer and GPU process RSS, PostgreSQL memory, compositor paint, and production resource use require separate instrumentation. The double-frame measurement provides a presentation opportunity and does not certify that pixels reached the display.

For higher assurance, repeat across a realistically sized stock batch, deployed infrastructure and expected users. The artificial latency setting is a DevTools request emulation with throughput left uncapped. No production traces or distribution-wide response budgets are collected by this benchmark. [Odoo 18 performance guide](https://www.odoo.com/documentation/18.0/developer/reference/backend/performance.html)

## Hardening build follow-up

A second local run against the migrated hardening database captured 16 samples per interaction after four warmups. The same read-only fixture workflow was used, with company scope and additional historical entries present. This is a release check on body size, request count and observed latency. It is unsuitable as a controlled improvement claim because the database, metadata and caches changed.

| Interaction | Median / P95 | Median requests | Median encoded body | Median observed JS heap |
| --- | ---: | ---: | ---: | ---: |
| Estate Desk refresh | 79.75 / 81.10 ms | 1 | 930 B | 23.81 MB |
| Estate Desk → native list | 80.30 / 113.70 ms | 3 | 8,661 B | 46.49 MB |
| Allocation preview refresh | 79.95 / 81.30 ms | 1 | 2,049 B | 26.00 MB |

The release CI also records a small browser profiling run as a raw JSON artifact. For externally facing decisions, use the time and heap definitions above and repeat the workload with production-shaped roles and records.

## Reproduce

Start an independently seeded portfolio demo using the [installation instructions](run.md). The script uses regular demo credentials and performs read-only navigation and previews. It leaves quotations, plans and approval states as they were.

```bash
python -m pip install playwright==1.56.0
python -m playwright install chromium

python scripts/bench_e2e.py --base-url http://127.0.0.1:8069 \
  --db odoo_portfolio --samples 12 --warmup 4 \
  --output /tmp/odoo-portfolio-e2e-local.json

python scripts/bench_e2e.py --base-url http://127.0.0.1:8069 \
  --db odoo_portfolio --samples 12 --warmup 4 --rtt-ms 100 \
  --output /tmp/odoo-portfolio-e2e-latency.json
```

Set `ODOO_PORTFOLIO_DEMO_PASSWORD` in the shell to the same secret used to seed the database. Use `--channel chrome` to run installed Chrome and `--case stock_preview` to capture a single interaction. The raw output excludes credentials, request bodies, response contents and document values. [Browser benchmark script](../scripts/bench_e2e.py)

## Language coverage

English is the source language for the workbench interfaces. Simplified Chinese comes from Odoo gettext files under each addon's `i18n/zh_CN.po`. Activate Chinese (Simplified) under **Settings → Translations → Languages**, then select the language in a user's preferences. Log back in or reload the Odoo Web client after changing the user's language. On an existing demo database, update the installed addons after the PO files change.

Locale changes cover translated menu and view labels and workbench state messages. Stored demo names, reasons, notes and database values remain the text that was originally entered. They may appear in Chinese in an otherwise English session. Review exported language entries before adding live business strings. [Odoo 18 translation guide](https://www.odoo.com/documentation/18.0/developer/howtos/translations.html)

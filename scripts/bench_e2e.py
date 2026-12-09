"""Measure warm Odoo UI interactions with Playwright and a browser PerformanceObserver."""
import argparse
import json
import os
import time
from pathlib import Path
from statistics import median

from playwright.sync_api import expect, sync_playwright


CASES = (
    {
        "name": "estate_desk_refresh",
        "login": "estate.agent.a",
        "action": "estate_desk.estate_desk_action",
        "root": ".o_estate_desk",
        "trigger": ".o_estate_desk_refresh",
        "ready": ".o_estate_desk_queues [data-queue=offer]",
        "rpc": ("get_estate_desk_snapshot",),
    },
    {
        "name": "estate_native_drill",
        "login": "estate.agent.a",
        "action": "estate_desk.estate_desk_action",
        "root": ".o_estate_desk",
        "trigger": "[data-queue=upcoming]",
        "ready": ".o_list_view",
        "rpc": ("web_search_read",),
    },
    {
        "name": "stock_preview",
        "login": "allocation.demo.planner",
        "action": "stock_allocation_workbench.action_allocation_workbench",
        "root": ".o_allocation_workbench",
        "trigger": ".o_allocation_controls > button",
        "ready": ".o_allocation_compare tbody [data-demand-id]",
        "rpc": ("get_workbench",),
    },
)

# Listen for the real DOM click, then wait for ready content and a response. Two
# animation frames measure readiness plus a presentation opportunity, not a
# compositor-confirmed paint. Resource sizes come from browser timing entries.
MEASURE = """({trigger, ready, rpc}) => {
    performance.clearResourceTimings();
    window.allocationBench = null;
    document.querySelector(trigger).addEventListener("click", () => {
        const start = performance.now();
        const tick = () => {
            const entries = performance.getEntriesByType("resource")
              .filter(entry => entry.startTime >= start && entry.name.includes("/web/"));
            const matched = entries.some(entry => rpc.some(name => entry.name.endsWith("/" + name)));
            if (!matched || !document.querySelector(ready) || document.querySelector(trigger)?.disabled) {
                if (performance.now() - start < 10000) {
                    requestAnimationFrame(tick);
                } else {
                    window.allocationBench = {error: "UI did not settle within 10 seconds"};
                }
                return;
            }
            requestAnimationFrame(() => requestAnimationFrame(() => {
                window.allocationBench = {
                    ready_ms: performance.now() - start,
                    endpoints: entries.map(entry => new URL(entry.name).pathname),
                    transfer_bytes: entries.reduce((sum, entry) => sum + entry.transferSize, 0),
                    encoded_body_bytes: entries.reduce((sum, entry) => sum + entry.encodedBodySize, 0),
                    decoded_body_bytes: entries.reduce((sum, entry) => sum + entry.decodedBodySize, 0),
                    js_heap_bytes: performance.memory?.usedJSHeapSize ?? null,
                };
            }));
        };
        requestAnimationFrame(tick);
    }, {capture: true, once: true});
}"""


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8069")
    parser.add_argument("--db", default="odoo_portfolio")
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=4)
    parser.add_argument("--rtt-ms", type=int, default=0, help="Chrome DevTools request latency in ms")
    parser.add_argument("--channel", help="Chromium channel, for example chrome")
    parser.add_argument("--output", type=Path, help="Write JSON to this path")
    parser.add_argument("--case", action="append", choices=[case["name"] for case in CASES])
    options = parser.parse_args()
    if options.samples < 1 or options.warmup < 0 or options.rtt_ms < 0:
        parser.error("samples must be positive and warmup/latency cannot be negative")
    return options


def login_and_open(browser, options, case, password):
    context = browser.new_context(viewport={"width": 1366, "height": 900})
    page = context.new_page()
    page.goto(f"{options.base_url}/web/login?db={options.db}")
    page.locator("input[name=login]").fill(case["login"])
    page.locator("input[name=password]").fill(password)
    page.locator("button[type=submit]").click()
    page.locator(".o_web_client").wait_for()
    if options.rtt_ms:
        session = context.new_cdp_session(page)
        session.send("Network.enable")
        session.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": options.rtt_ms, "downloadThroughput": -1, "uploadThroughput": -1,
        })
    open_case(page, options, case)
    return context, page


def open_case(page, options, case):
    page.goto(f"{options.base_url}/odoo/action-{case['action']}")
    expect(page.locator(case["root"])).to_be_visible()
    expect(page.locator(case["trigger"])).to_be_enabled()
    page.wait_for_load_state("networkidle")


def measure(page, case):
    page.evaluate(MEASURE, {name: case[name] for name in ("trigger", "ready", "rpc")})
    before = time.perf_counter()
    page.locator(case["trigger"]).click()
    page.wait_for_function("window.allocationBench !== null", timeout=12_000)
    row = page.evaluate("window.allocationBench")
    if row.get("error"):
        raise RuntimeError(f"{case['name']}: {row['error']}")
    row["harness_ms"] = (time.perf_counter() - before) * 1000
    row["requests"] = len(row["endpoints"])
    return row


def summary(rows):
    metrics = (
        "ready_ms", "harness_ms", "requests", "transfer_bytes",
        "encoded_body_bytes", "decoded_body_bytes", "js_heap_bytes",
    )
    result = {}
    for name in metrics:
        numbers = sorted(row[name] for row in rows if row[name] is not None)
        result[name] = {
            "median": round(median(numbers), 2),
            "p95": round(numbers[(95 * len(numbers) + 99) // 100 - 1], 2),
        } if numbers else None
    return result


def main():
    options = arguments()
    password = os.environ.get("ODOO_PORTFOLIO_DEMO_PASSWORD")
    if not password:
        raise SystemExit("Set ODOO_PORTFOLIO_DEMO_PASSWORD to the local seed password.")
    payload = {"samples": options.samples, "warmup": options.warmup, "latency_ms": options.rtt_ms, "cases": {}}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=options.channel)
        payload["chromium_version"] = browser.version
        for case in CASES:
            if options.case and case["name"] not in options.case:
                continue
            context, page = login_and_open(browser, options, case, password)
            rows = []
            for index in range(options.warmup + options.samples):
                if index and case["name"] == "estate_native_drill":
                    open_case(page, options, case)
                row = measure(page, case)
                if index >= options.warmup:
                    rows.append(row)
            payload["cases"][case["name"]] = {"summary": summary(rows), "samples": rows}
            context.close()
        browser.close()
    output = json.dumps(payload, indent=2)
    if options.output:
        options.output.write_text(output + "\n", encoding="utf-8")
    print(json.dumps({name: result["summary"] for name, result in payload["cases"].items()}, indent=2))


if __name__ == "__main__":
    main()

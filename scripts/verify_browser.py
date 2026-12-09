"""Verify public demo flows in Chrome after a database upgrade."""

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.request import Request, urlopen
import json

from playwright.sync_api import expect, sync_playwright

SITE = sys.argv[1].rstrip("/")
PASSWORD = os.environ["ODOO_PORTFOLIO_DEMO_PASSWORD"]
ESTATE_DESK = "/odoo/action-estate_desk.estate_desk_action"
ALLOC_DESK = "/odoo/action-stock_allocation_workbench.action_allocation_workbench"


def login(browser, username):
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.goto(f"{SITE}/web/login?db=odoo_portfolio")
    page.locator('input[name="login"]').fill(username)
    page.locator('input[name="password"]').fill(PASSWORD)
    page.get_by_role("button", name="Log in", exact=True).click()
    page.wait_for_url("**/odoo**")
    return page


def rpc(page, model, method, args, kwargs=None):
    response = page.request.post(
        f"{SITE}/web/dataset/call_kw/{model}/{method}",
        data={"jsonrpc": "2.0", "method": "call", "params": {
            "model": model, "method": method, "args": args, "kwargs": kwargs or {},
        }},
    ).json()
    assert "result" in response, response.get("error", {}).get("data", {}).get("message")
    return response["result"]


def check_estate(browser):
    manager = login(browser, "estate.manager")
    agent = login(browser, "estate.agent.a")
    url = SITE + ESTATE_DESK
    manager.goto(url)
    desk = manager.locator(".o_estate_desk")
    expect(desk).to_be_visible()
    # The main-company ambiguous fixture stays pending for review alongside the standard demo.
    expect(desk.locator('[data-queue="offer"] .o_estate_desk_queue_count')).to_have_text("2")
    expect(desk.get_by_text("海棠公寓 A · 明日带看", exact=True)).to_be_visible()

    # 模拟传输中断，保留工作台最后一次成功读到的队列。
    def abort_data(route):
        if any(key in route.request.url for key in ("snapshot", "has_group")):
            route.abort()
        else:
            route.continue_()

    routes = "**/web/dataset/call_kw/**"
    manager.route(routes, abort_data)
    desk.get_by_role("button", name="Refresh", exact=True).click()
    expect(desk.get_by_role("button", name="Retry", exact=True)).to_be_visible()
    expect(desk.locator('[data-queue="offer"] .o_estate_desk_queue_count')).to_have_text("2")
    manager.unroute(routes, abort_data)
    desk.get_by_role("button", name="Retry", exact=True).click()
    expect(desk.get_by_role("alert")).to_have_count(0)
    desk.locator('[data-queue="offer"]').click()
    expect(manager.locator(".o_data_row")).to_have_count(2)
    manager.locator(".o_data_row").filter(has_text="海棠公寓 A").click()
    accept = manager.get_by_role("button", name="Accept Offer", exact=True)
    expect(accept).to_be_visible()

    agent.goto(url)
    agent.locator('[data-queue="offer"]').click()
    expect(agent.locator(".o_data_row")).to_have_count(1)
    agent.locator(".o_data_row").filter(has_text="海棠公寓 A").click()
    expect(agent.get_by_role("button", name="Accept Offer", exact=True)).to_have_count(0)

    accept.click()
    expect(accept).to_have_count(0)
    [house] = rpc(manager, "estate.property", "search_read", [[["name", "=", "海棠公寓 A"]]], {
        "fields": ["selling_price", "state"],
    })
    assert (house["state"], house["selling_price"]) == ("offer_accepted", 700000)
    print("Estate UI verified role separation, retry and approval price.")


def competing_approvals(browser, batch_id, plan_ids):
    managers = [login(browser, "allocation.demo.manager") for _ in plan_ids]
    sessions = [
        next(cookie["value"] for cookie in manager.context.cookies() if cookie["name"] == "session_id")
        for manager in managers
    ]
    starting_line = Barrier(len(sessions))

    def approve(target):
        plan_id, session = target
        payload = {
            "jsonrpc": "2.0", "method": "call",
            "params": {"model": "allocation.batch", "method": "action_approve_plan",
                       "args": [[batch_id], plan_id], "kwargs": {}},
        }
        request = Request(
            f"{SITE}/web/dataset/call_kw/allocation.batch/action_approve_plan",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Cookie": f"session_id={session}"},
        )
        starting_line.wait(timeout=15)
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    with ThreadPoolExecutor(max_workers=len(sessions)) as pool:
        outcomes = list(pool.map(approve, zip(plan_ids, sessions, strict=True)))
    accepted = [result["result"] for result in outcomes if "result" in result]
    errors = [result["error"]["data"]["name"] for result in outcomes if "error" in result]
    assert len(accepted) == 1 and errors == ["odoo.exceptions.UserError"], outcomes
    return accepted[0]


def check_allocation(browser):
    planner = login(browser, "allocation.demo.planner")
    [batch] = rpc(planner, "allocation.batch", "search_read", [[["sku", "=", "FILTER-X3"]]], {
        "fields": ["name", "revision"],
    })
    batch_id = batch["id"]
    planner.goto(SITE + ALLOC_DESK)
    planner.get_by_role("combobox", name="Allocation Batches").select_option(str(batch_id))
    expect(planner.get_by_text("SO-T-C", exact=True).first).to_be_visible()
    planner.locator('button[data-strategy="complete"]').click()
    expect(planner.locator("[data-completion-proof]")).to_be_visible()
    scenario = planner.locator("[data-supply-scenario]")
    scenario.locator("summary").click()
    scenario.locator("[data-supply-qty]").fill("79")
    scenario.get_by_role("button", name="Run scenario", exact=True).click()
    expect(scenario.locator("[data-supply-impact]")).to_have_text(
        re.compile(r"SO-T-A.*SO-T-B", re.S), timeout=10000,
    )
    planner.get_by_role("button", name="SO-T-B", exact=True).click()
    counterfactual = planner.locator("[data-order-counterfactual]")
    expect(counterfactual).to_contain_text("65")
    planner.get_by_role("button", name="SO-T-B", exact=True).click()
    reason = "Keep the urgent order whole."
    planner.get_by_role("textbox", name="Reason for approval").fill(reason)
    submit = planner.get_by_role("button", name="Submit for approval", exact=True)

    # Serve the normal request to PostgreSQL, then lose its response on the browser side.
    def drop_committed_response(route):
        forwarded = route.fetch()
        assert "result" in forwarded.json()
        route.abort()

    submission = "**/web/dataset/call_kw/allocation.batch/action_submit_plan"
    planner.route(submission, drop_committed_response, times=1)
    submit.click()
    replay = planner.locator("[data-retry-operation]")
    expect(replay).to_be_visible()
    expect(submit).to_be_disabled()
    [committed] = rpc(planner, "allocation.batch", "get_workbench", [[batch_id]])["plans"]

    replay.click()
    expect(planner.locator(".o_allocation_feedback.is-success")).to_be_visible()
    expect(planner.get_by_text(reason, exact=True)).to_be_visible()
    snapshot = rpc(planner, "allocation.batch", "get_workbench", [[batch_id]])
    assert [plan["id"] for plan in snapshot["plans"]] == [committed["id"]]
    assert snapshot["totals"]["allocated"] == 80
    assert snapshot["totals"]["due_complete"] == 1 and snapshot["totals"]["complete_complete"] == 2
    assert snapshot["totals"]["next_completion_minimum_units"] == 105
    [first] = snapshot["plans"]
    alternative = "fifo" if first["strategy"] != "fifo" else "due"
    other_plan = rpc(planner, "allocation.batch", "action_submit_plan", [
        [batch_id], alternative, snapshot["batch"]["revision"], "Compare approval serialization.",
    ])
    approved = competing_approvals(browser, batch_id, [first["id"], other_plan])
    final = rpc(planner, "allocation.batch", "get_workbench", [[batch_id]])
    assert final["batch"]["approved_plan_id"] == approved
    assert sorted(plan["state"] for plan in final["plans"]) == ["approved", "superseded"]
    print("Allocation recovered from a committed response drop; two parallel approvals chose exactly one.")


def check_chinese_locale(browser):
    desk = login(browser, "estate.agent.b")
    desk.goto(SITE + ESTATE_DESK)
    expect(desk.get_by_role("heading", name="经纪工作台", exact=True)).to_be_visible()
    allocation = login(browser, "allocation.demo.peer")
    allocation.goto(SITE + ALLOC_DESK)
    expect(allocation.get_by_role("heading", name="缺货分配工作台", exact=True)).to_be_visible()
    print("Simplified Chinese titles rendered for authenticated Estate Desk and Allocation Workbench users.")


def check_hoot(browser):
    admin = login(browser, "admin")
    with admin.expect_console_message(
        predicate=lambda message: "Test suite succeeded" in message.text or "Test suite failed" in message.text,
        timeout=60000,
    ) as outcome:
        admin.goto(f"{SITE}/web/tests?headless&loglevel=2&preset=desktop&id=9d0c036c")
    assert "succeeded" in outcome.value.text, outcome.value.text
    print("Owl HOOT suite passed.")


with sync_playwright() as playwright:
    launch_args = {"executable_path": os.environ["ODOO_VERIFY_CHROME"]} if "ODOO_VERIFY_CHROME" in os.environ else {}
    browser = playwright.chromium.launch(**launch_args)
    try:
        check_estate(browser)
        check_allocation(browser)
        check_hoot(browser)
        check_chinese_locale(browser)
    finally:
        browser.close()

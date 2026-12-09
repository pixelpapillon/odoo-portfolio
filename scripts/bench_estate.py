"""在一次性 Odoo 18 Shell 数据库里运行聚合与并发验证，参见 docs/estate-analysis.md。"""

import gc
import hashlib
import json
import os
from datetime import datetime, timedelta
from statistics import median
from time import perf_counter_ns
import tracemalloc

from psycopg2 import errors

from odoo import SUPERUSER_ID, api


def seed_statistics(env, property_count, offer_count, visit_count):
    """同样输入经正常 ORM 写入，准备时间单独排除。"""
    buyer = env["res.partner"].create({"name": "房产基准测试客户"})
    properties = env["estate.property"].create([
        {"name": f"基准房产 {number}", "expected_price": 600000}
        for number in range(property_count)
    ])
    properties.action_list()
    offers = env["estate.property.offer"].create([
        {"property_id": prop.id, "buyer_id": buyer.id, "price": 400000 + index}
        for prop in properties
        for index in range(offer_count)
    ])
    offers[::2].action_submit()
    visits_model = env["estate.property.visit"]
    start = datetime(2030, 1, 10)
    visits_model.create([
        {"property_id": prop.id, "name": f"基准看房 {index}", "start_at": start + timedelta(hours=index)}
        for prop in properties
        for index in range(visit_count)
    ])
    env.flush_all()
    env.cr.execute("ANALYZE estate_property_offer")
    env.cr.execute("ANALYZE estate_property_visit")
    return properties


def measure_statistics(env):
    property_count = int(os.getenv("ESTATE_BENCH_PROPERTIES", "150"))
    offer_count = int(os.getenv("ESTATE_BENCH_OFFERS", "40"))
    visit_count = int(os.getenv("ESTATE_BENCH_VISITS", "10"))
    repetitions = int(os.getenv("ESTATE_BENCH_REPEATS", "9"))
    properties = seed_statistics(env, property_count, offer_count, visit_count)

    def compute():
        # 清 ORM 缓存而保留预热的 PostgreSQL 缓存，直接比较两版真实计算方法。
        before = env.cr.sql_log_count
        start = perf_counter_ns()
        properties._compute_child_counts()
        properties._compute_highest_offer()
        duration_ms = (perf_counter_ns() - start) / 1_000_000
        queries = env.cr.sql_log_count - before
        outputs = [(prop.visit_count, prop.offer_count, prop.highest_offer) for prop in properties]
        return outputs, duration_ms, queries

    timings, queries = [], []
    previous_outputs = None
    for iteration in range(repetitions + 1):
        env.invalidate_all()
        outputs, duration, sql_queries = compute()
        if previous_outputs is not None:
            assert outputs == previous_outputs
        previous_outputs = outputs
        if iteration:
            timings.append(duration)
            queries.append(sql_queries)

    env.invalidate_all()
    gc.collect()
    tracemalloc.start()
    try:
        _, _, _ = compute()
        peak_bytes = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    return {
        "properties": property_count,
        "offers": property_count * offer_count,
        "visits": property_count * visit_count,
        "samples_ms": [round(duration, 2) for duration in timings],
        "median_ms": round(median(timings), 2),
        "sql_count": sorted(set(queries)),
        "python_peak_bytes": peak_bytes,
        "outputs_sha256": hashlib.sha256(json.dumps(previous_outputs).encode()).hexdigest(),
    }


def verify_repeatable_read(env):
    """用两个真实、独立的数据库事务复现竞争报价进入期间的审核。"""
    if env.registry.in_test_mode():
        raise RuntimeError("运行此验证需使用独立 Odoo Shell，不能使用事务测试代理游标。")

    # 在独立验证库用正常模型入口创建前台已提交的报价，再提交准备事务。
    with env.registry.cursor() as setup_cr:
        setup = api.Environment(setup_cr, SUPERUSER_ID, {})
        buyer = setup["res.partner"].create({"name": "并发验证客户"})
        prop = setup["estate.property"].create({"name": "并发验证房产", "expected_price": 550000})
        prop.action_list()
        first = setup["estate.property.offer"].create({
            "property_id": prop.id, "buyer_id": buyer.id, "price": 510000,
        })
        first.action_submit()
        property_id, buyer_id, first_id = prop.id, buyer.id, first.id

    # 审核游标先读取旧快照，再让另一个真实事务建立尚未提交的竞争报价。
    with env.registry.cursor() as approve_cr:
        approving = api.Environment(approve_cr, SUPERUSER_ID, {})
        fetched = approving["estate.property"].browse(property_id)
        assert fetched.state == "listed"
        approve_cr.execute("SHOW transaction_isolation")
        isolation = approve_cr.fetchone()[0]
        with env.registry.cursor() as insert_cr:
            entering = api.Environment(insert_cr, SUPERUSER_ID, {})
            draft = entering["estate.property.offer"].create({
                "property_id": property_id, "buyer_id": buyer_id, "price": 590000,
            })
            draft_id = draft.id
        try:
            approving["estate.property.offer"].browse(first_id).action_accept()
            first_attempt = "committed"
        except errors.SerializationFailure as error:
            first_attempt = error.pgcode
            approve_cr.rollback()

    # Odoo HTTP 会重试整个事务。Shell 中显式开启新事务，验证重试后的业务结果。
    if first_attempt == "40001":
        with env.registry.cursor() as retry_cr:
            retry = api.Environment(retry_cr, SUPERUSER_ID, {})
            retry["estate.property.offer"].browse(first_id).action_accept()

    with env.registry.cursor() as read_cr:
        reading = api.Environment(read_cr, SUPERUSER_ID, {})
        prop = reading["estate.property"].browse(property_id)
        return {
            "isolation": isolation,
            "first_attempt": first_attempt,
            "draft_after_approval": reading["estate.property.offer"].browse(draft_id).state,
            "accepted_count": reading["estate.property.offer"].search_count([
                ("property_id", "=", property_id), ("state", "=", "accepted"),
            ]),
            "has_expected_winner_and_price": prop.accepted_offer_id.id == first_id and prop.selling_price == 510000,
        }


if not env.cr.dbname.startswith("odoo_estate_audit_"):
    raise RuntimeError("请使用以 odoo_estate_audit_ 开头的一次性验证库。")

if os.getenv("ESTATE_AUDIT_MODE", "stats") == "concurrency":
    print(json.dumps(verify_repeatable_read(env), ensure_ascii=False))
else:
    print(json.dumps(measure_statistics(env), ensure_ascii=False))

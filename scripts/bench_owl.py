"""以 Odoo Shell 运行的经纪工作台基准。在空的 odoo_owl_* 库里装 estate_desk 后运行。"""
from datetime import timedelta
import os
from statistics import median
from time import perf_counter

from odoo import Command, fields


VISIT_MODEL = "estate.property.visit"
OFFER_MODEL = "estate.property.offer"
PROPERTY_MODEL = "estate.property"
PROPERTIES = 40
VISITS = int(os.environ.get("ODOO_OWL_BENCH_VISITS", "30000"))
OFFERS = int(os.environ.get("ODOO_OWL_BENCH_OFFERS", "12000"))
SAMPLES = 30
WARMUP = 5
MARKER = "estate_desk.benchmark_capture"


def seed(env):
    """公开业务 ORM 生成数据，记录一个可在同一数据库复测的 UTC 时点。"""
    settings = env["ir.config_parameter"]
    if settings.get_param(MARKER):
        previous_size = settings.get_param(f"{MARKER}.size")
        if previous_size != f"{VISITS},{OFFERS}":
            raise RuntimeError("以新数据量运行基准时请创建另一个专用库。")
        return fields.Datetime.to_datetime(settings.get_param(MARKER))
    if env[VISIT_MODEL].search_count([]) or env[OFFER_MODEL].search_count([]):
        raise RuntimeError("基准脚本只接受专用空库或此前由本脚本填充的库。")
    password = os.environ.get("ODOO_OWL_BENCH_PASSWORD")
    users = env["res.users"].with_context(no_reset_password=True)
    roles = (
        ("owl.bench.a", "经纪 A", "estate_practice.group_estate_agent"),
        ("owl.bench.b", "经纪 B", "estate_practice.group_estate_agent"),
        ("owl.bench.manager", "主管", "estate_practice.group_estate_manager"),
    )
    agent_a, agent_b, manager = users.create([
        {
            "login": login, "name": name, "tz": "Asia/Shanghai",
            "groups_id": [Command.set((env.ref("base.group_user") | env.ref(group)).ids)],
            **({"password": password} if password else {}),
        }
        for login, name, group in roles
    ])
    buyer = env["res.partner"].create({"name": "基准专用购房人"})
    properties = env[PROPERTY_MODEL].with_user(manager).create([
        {"name": f"基准房源 {index:02}", "expected_price": 550_000, "agent_id": (agent_a | agent_b)[index % 2].id}
        for index in range(PROPERTIES)
    ])
    for house in properties:
        house.action_list()
    captured = fields.Datetime.now()
    for base in range(0, VISITS, 1_000):
        values = []
        for index in range(base, min(base + 1_000, VISITS)):
            # 使用独立于房源索引的分类，否则偶数与奇数负责人会偏向特定队列。
            phase = ((index // PROPERTIES) + (index % PROPERTIES)) % 5
            offset = (120, -5, -120, -180, 180)[phase]
            start = captured + timedelta(minutes=offset, seconds=(index % 60))
            values.append({
                "name": f"基准带看 {index:05}", "property_id": properties[index % PROPERTIES].id,
                "customer_id": buyer.id, "start_at": start, "end_at": start + timedelta(minutes=30),
            })
        visits = env[VISIT_MODEL].with_user(manager).create(values)
        visits.filtered(lambda visit: visit.start_at < captured - timedelta(minutes=150)).action_mark_done()
    for base in range(0, OFFERS, 1_000):
        offers = env[OFFER_MODEL].with_user(manager).create([
            {"property_id": properties[index % PROPERTIES].id, "buyer_id": buyer.id, "price": 500_000 + index}
            for index in range(base, min(base + 1_000, OFFERS))
        ])
        offers[::2].action_submit()
    settings.set_param(MARKER, fields.Datetime.to_string(captured))
    settings.set_param(f"{MARKER}.size", f"{VISITS},{OFFERS}")
    env.cr.commit()
    # 让 PostgreSQL 优化器使用已填充表的最新统计信息。
    env.cr.execute("ANALYZE estate_property_visit")
    env.cr.execute("ANALYZE estate_property_offer")
    env.cr.commit()
    return captured


def standalone_counts(env, captured):
    """模拟按新业务口径逐队列 search_count，保证两种实现对比同一语义。"""
    team = env.user.has_group("estate_practice.group_estate_manager")
    owner = [] if team else [("agent_id", "=", env.uid)]
    visit = env[VISIT_MODEL]
    offer = env[OFFER_MODEL]
    scheduled = [*owner, ("state", "=", "scheduled")]
    cutoff = fields.Datetime.to_string(captured)
    upcoming = [*scheduled, ("start_at", ">", cutoff)]
    counts = [
        visit.search_count(upcoming),
        visit.search_count([*scheduled, ("start_at", "<=", cutoff), ("end_at", ">", cutoff)]),
        visit.search_count([*scheduled, ("end_at", "<=", cutoff)]),
        offer.search_count([*owner, ("state", "=", "submitted")]),
    ]
    preview = visit.search_read(upcoming, ["name", "property_id", "start_at"], order="start_at asc, id asc", limit=6)
    return counts, [row["id"] for row in preview]


def combined_snapshot(env, captured):
    snapshot = env[PROPERTY_MODEL]._estate_desk_snapshot(captured)
    return [queue["count"] for queue in snapshot["queues"]], [row["id"] for row in snapshot["visits"]]


def trial(method, env, captured):
    # 每一轮都清 ORM 记录缓存且仍有 PostgreSQL 热缓存。只计实际数据访问。
    env.invalidate_all()
    before = env.cr.sql_log_count
    start = perf_counter()
    result = method(env, captured)
    elapsed = (perf_counter() - start) * 1_000
    return result, (elapsed, env.cr.sql_log_count - before)


def summarize(samples):
    times = sorted(milliseconds for milliseconds, _ in samples)
    percentile = times[(95 * len(times) + 99) // 100 - 1]
    queries = sorted({count for _, count in samples})
    return f"median={median(times):.2f} ms  p95={percentile:.2f} ms  SQL={queries}"


def main(env):
    if not env.cr.dbname.startswith("odoo_owl_"):
        raise RuntimeError("请使用 odoo_owl_ 开头的专用基准库。")
    if VISITS < 1 or OFFERS < 1:
        raise ValueError("基准要求至少一条带看与一条报价。")
    captured = seed(env)
    if os.environ.get("ODOO_OWL_SEED_ONLY") == "1":
        print(f"已准备基准数据，UTC {captured}")
        return
    print(f"{VISITS:,} 次预约，{OFFERS:,} 条报价，{PROPERTIES} 套房源；UTC {captured}；{SAMPLES} 轮/策略/角色")
    for login in ("owl.bench.a", "owl.bench.manager"):
        user = env["res.users"].search([("login", "=", login)])
        scoped_env = env(user=user.id)
        before_samples, after_samples = [], []
        for idx in range(WARMUP + SAMPLES):
            methods = (standalone_counts, combined_snapshot) if idx % 2 == 0 else (combined_snapshot, standalone_counts)
            rounds = {method: trial(method, scoped_env, captured) for method in methods}
            before_result, before_stats = rounds[standalone_counts]
            after_result, after_stats = rounds[combined_snapshot]
            assert before_result == after_result, (before_result, after_result)
            if idx >= WARMUP:
                before_samples.append(before_stats)
                after_samples.append(after_stats)
        print(f"{login} counts={after_result[0]} preview={len(after_result[1])}")
        print(f"  独立 ORM 查询 {summarize(before_samples)}")
        print(f"  聚合快照     {summarize(after_samples)}")


main(env)

"""在本地演示数据库创建一组可重复使用的缺货分配情景。"""

from datetime import timedelta

from odoo import Command, fields


def _demo_record(env, key, model, values):
    # XML ID 与 Python 的 seed 键对应，再运行时可找回同一条记录。
    module = "stock_allocation_workbench"
    name = f"seed_{key}"
    record = env.ref(f"{module}.{name}", raise_if_not_found=False)
    if record:
        return record

    # 创建走模型的 ORM 入口，会执行角色检查、字段约束和修订号逻辑。
    record = env[model].create(values)
    # 只有外部标识由管理员模式写入，业务记录仍保留实际的创建用户。
    env["ir.model.data"].sudo().create({
        "module": module,
        "name": name,
        "model": model,
        "res_id": record.id,
        "noupdate": True,
    })
    return record


def seed_allocation_demo(env, password):
    # 密码由本机初始化脚本传入，源代码里没有可登录的固定口令。
    if not isinstance(password, str) or not password:
        raise ValueError("请输入演示用户的本机密码。")

    # 组和用户先按管理员权限准备，业务演示使用真实岗位账号写入。
    env = env(su=True)
    internal_group = env.ref("base.group_user")
    planner_group = env.ref("stock_allocation_workbench.group_allocation_planner")
    manager_group = env.ref("stock_allocation_workbench.group_allocation_manager")
    user_env = env(context=dict(env.context, no_reset_password=True))

    # 两个计划员互不属于同一负责范围，审批员可以查看团队计划。
    users = {}
    for key, name, group in (
        ("planner", "华东计划员 · 林悦", planner_group),
        ("manager", "供应链主管 · 顾晨", manager_group),
        ("peer", "华南计划员 · 周敏", planner_group),
    ):
        users[key] = _demo_record(user_env, f"user_{key}", "res.users", {
            "name": name,
            "login": f"allocation.demo.{key}",
            "password": password,
            "groups_id": [Command.set([internal_group.id, group.id])],
            "company_id": env.company.id,
            "company_ids": [Command.set(env.company.ids)],
            "tz": "Asia/Shanghai",
        })

    # 虚构客户共用原生联系人表，前台可看到真实 Many2one 的显示效果。
    customers = {}
    for key, name in (
        ("a", "青屿生活 · 杭州"),
        ("b", "北岸商贸 · 苏州"),
        ("c", "澄湖超市 · 上海"),
        ("d", "云谷商超 · 宁波"),
        ("peer", "远山商贸 · 广州"),
    ):
        customers[key] = _demo_record(env, f"partner_{key}", "res.partner", {
            "name": name,
            "is_company": True,
        })

    # 华东计划员看到主样例。同公司的华南计划员有独立批次用于验证记录规则。
    batch_specs = (
        ("ready", "planner", "华东仓 · 滤芯缺货分配", "FILTER-X1", "华东仓", 100),
        ("tradeoff", "planner", "华东仓 · 齐套策略对比", "FILTER-X3", "华东仓", 80),
        ("peer", "peer", "华南仓 · 备货复核", "FILTER-X2", "华南仓", 12),
    )
    batches = {}
    for key, owner, label, sku, warehouse, available in batch_specs:
        owner_env = env(user=users[owner].id, su=False)
        batches[key] = _demo_record(owner_env, f"batch_{key}", "allocation.batch", {
            "name": label,
            "sku": sku,
            "warehouse": warehouse,
            "available_qty": available,
            "owner_id": users[owner].id,
        })

    # 今天按运营角色的时区确定。三个承诺日都比下单时间晚。
    now = fields.Datetime.now()
    today = fields.Date.context_today(batches["ready"].with_context(tz="Asia/Shanghai"))
    # FIFO 顺序是 A、B、C，三张需求优先级相同。交期顺序是 C、B、A。
    order_specs = (
        ("a", "ready", "SO-A", 60, 7, 3),
        ("b", "ready", "SO-B", 60, 5, 1),
        ("c", "ready", "SO-C", 40, 3, 0),
        # 最早的大单可以和 D 一同齐套，两套已有顺序都先把剩余 25 件给 B。
        ("tradeoff_a", "tradeoff", "SO-T-A", 55, 7, 0),
        ("tradeoff_b", "tradeoff", "SO-T-B", 40, 6, 1),
        ("tradeoff_c", "tradeoff", "SO-T-C", 40, 5, 2),
        ("tradeoff_d", "tradeoff", "SO-T-D", 25, 4, 3),
        ("peer", "peer", "SO-SOUTH", 15, 2, 2),
    )
    demands = {}
    for key, batch_key, reference, quantity, ordered_days_ago, promised_in_days in order_specs:
        batch = batches[batch_key]
        demands[key] = _demo_record(batch.env, f"demand_{key}", "allocation.demand", {
            "batch_id": batch.id,
            "reference": reference,
            "partner_id": customers[key.removeprefix("tradeoff_")].id,
            "quantity": quantity,
            "ordered_at": now - timedelta(days=ordered_days_ago),
            "promised_date": today + timedelta(days=promised_in_days),
            "priority": 0,
        })

    # 由调用者决定何时提交事务，后续仍可用稳定的 XML ID 找到样例。
    return {
        "users": {key: record.id for key, record in users.items()},
        "batches": {key: record.id for key, record in batches.items()},
        "demands": {key: record.id for key, record in demands.items()},
    }

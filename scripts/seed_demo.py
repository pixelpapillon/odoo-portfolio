"""为独立的 Odoo 作品集演示数据库创建房产和缺货分配样本。"""

import os
from datetime import timedelta

from odoo import Command, fields
from odoo.addons.stock_allocation_workbench.demo.seed import seed_allocation_demo


def add_user(env, login, name, group_xmlid, password):
    """建立一个带业务组的真实普通用户，让权限验收走正常代码路径。"""
    # 业务角色和内部用户资格都写清楚，界面的 Access Rights 可直接查看。
    groups = env.ref("base.group_user") | env.ref(group_xmlid)
    # 禁用安装演示账号时不需要发出的密码重置邮件。
    users = env["res.users"].with_context(no_reset_password=True)
    # 角色账号只用于这个可单独启动的练习库。
    return users.create({
        "login": login,  # 浏览器登录用的稳定标识。
        "name": name,  # 内部业务界面展示的角色名称。
        "password": password,  # Odoo 会按密码字段的正常流程保存摘要。
        "tz": "Asia/Shanghai",  # 表单按学习者本地时区显示时间。
        "groups_id": [Command.set(groups.ids)],  # 令授权来源便于逐项检查。
    })


def seed_estate(env, password):
    """用业务用户建立种子记录，顺手验证它们拥有该场景所需的权限。"""
    # 创建两位同组经纪，便于区分模型权限与记录权限。
    agent_a = add_user(env, "estate.agent.a", "房产经纪 A", "estate_practice.group_estate_agent", password)
    agent_b = add_user(env, "estate.agent.b", "房产经纪 B", "estate_practice.group_estate_agent", password)
    # 主管具备分派与确认权限，和经纪共享同一个业务数据库。
    manager = add_user(env, "estate.manager", "房产主管", "estate_practice.group_estate_manager", password)
    # 用标准联系人承载买卖双方，建立 Many2one 关联。
    seller, buyer = env["res.partner"].create([
        {"name": "演示房东 周女士"},  # 虚拟卖方有独立联系人记录。
        {"name": "演示客户 林先生"},  # 虚拟买方可被预约和报价引用。
    ])
    # 创建示例房源时用主管身份，正常经过负责人字段的权限检查。
    properties = env["estate.property"].with_user(manager)
    # 明确价格和负责人，使过滤器及双账号对照都有预期结果。
    bay, court, studio = properties.create([
        {"name": "海棠公寓 A", "expected_price": 680000, "agent_id": agent_a.id, "customer_id": seller.id},
        {"name": "桂花花园 B", "expected_price": 480000, "agent_id": agent_b.id, "customer_id": seller.id},
        {"name": "运河公寓 A", "expected_price": 560000, "agent_id": agent_a.id, "customer_id": seller.id},
    ])
    # 通过正常按钮对应的业务方法把房源置成可预约和报价。
    for house in (bay, court, studio):
        house.action_list()

    # 同一个 now 用于预约起止，避免逐条计算导致边界偏移。
    now = fields.Datetime.now()
    # 各记录由归属经纪创建，测试有实际用户记录范围。
    appointments = [
        (bay, agent_a, "海棠公寓 A · 明日带看", now + timedelta(days=1)),
        (studio, agent_a, "运河公寓 A · 逾期带看", now - timedelta(days=1)),
        (court, agent_b, "桂花花园 B · 明日带看", now + timedelta(days=2)),
    ]
    # 初始状态由模型默认值设置，脚本与网页表单共用逻辑。
    for house, agent, title, start in appointments:
        env["estate.property.visit"].with_user(agent).create({
            "name": title,  # 让网页搜索能直接定位演示记录。
            "property_id": house.id,  # 负责人由关联房源推导。
            "customer_id": buyer.id,  # 安排带看的客户。
            "start_at": start,  # 仍未完成的过去预约应显示为逾期。
            "end_at": start + timedelta(hours=1),  # 满足结束晚于开始的模型约束。
        })

    # 每位经纪各有一条待确认报价，主管会看到两人的数量之和。
    for house, agent, price in ((bay, agent_a, 700000), (court, agent_b, 490000)):
        offer = env["estate.property.offer"].with_user(agent).create({
            "property_id": house.id,  # 报价归属于已挂牌的房源。
            "buyer_id": buyer.id,  # 报价的客户来自已有联系人。
            "price": price,  # 提供正数金额，用于后续支付约束和最高报价汇总。
        })
        # 使用实际提交方法，初次登录时工作台立刻有待确认内容可验证。
        offer.action_submit()


# Odoo shell 通过标准输入执行本文件，并在此处提供 env。
settings = env["ir.config_parameter"]
marker = "odoo_portfolio.demo_seeded"
allocation_marker = "odoo_portfolio.demo_seeded.stock_allocation_v2"
if env.cr.dbname != "odoo_portfolio":
    raise RuntimeError("请在独立的 odoo_portfolio 示例库中运行此脚本。")
if settings.get_param(allocation_marker):
    print("作品集演示数据已存在。")
else:
    password = os.environ.get("ODOO_PORTFOLIO_DEMO_PASSWORD", "")
    if len(password) < 12:
        raise ValueError("请设置至少 12 字符的 ODOO_PORTFOLIO_DEMO_PASSWORD。")
    # 首发版本的演示库已经有房产与账号。用新种子补齐库存场景时保留它们。
    if not settings.get_param(marker):
        seed_estate(env, password)
        settings.set_param(marker, "1")
    seed_allocation_demo(env, password)
    settings.set_param(allocation_marker, "1")
    env.cr.commit()
    print("房产和缺货分配演示数据已创建。")

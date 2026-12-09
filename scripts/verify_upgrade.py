"""Create and verify historical data across a tagged baseline and the current addons."""

import os

phase = os.environ["ODOO_PORTFOLIO_VERIFY_PHASE"]
if env.cr.dbname != "odoo_portfolio":
    raise RuntimeError("Use the isolated odoo_portfolio verification database.")

if phase == "baseline":
    # 保存已审批旧策略和已成交的来源关系，让迁移验证覆盖历史数据。
    password = os.environ["ODOO_PORTFOLIO_DEMO_PASSWORD"]
    env.ref("base.user_admin").password = password
    batch = env.ref("stock_allocation_workbench.seed_batch_peer")
    planner = env.ref("stock_allocation_workbench.seed_user_peer")
    manager = env.ref("stock_allocation_workbench.seed_user_manager")
    plan_id = batch.with_user(planner).action_submit_plan("fifo", batch.revision, "Baseline upgrade fixture")
    batch.with_user(manager).action_approve_plan(plan_id)
    property_manager = env["res.users"].search([("login", "=", "estate.manager")], limit=1)
    offer = env["estate.property.offer"].search([("property_id.name", "=", "桂花花园 B")], limit=1)
    offer.with_user(property_manager).action_accept()
    offer.property_id.with_user(property_manager).action_mark_sold()
    env.cr.commit()
elif phase == "current":
    batch = env.ref("stock_allocation_workbench.seed_batch_peer")
    plan = batch.approved_plan_id
    assert (batch.state, plan.state, plan.strategy, len(plan.line_ids)) == ("approved", "approved", "fifo", 1)
    assert plan.line_ids.allocated_qty == 12
    sold = env["estate.property"].search([("name", "=", "桂花花园 B")], limit=1)
    assert sold.state == "sold" and sold.selling_price == 490000
    assert sold.accepted_offer_id.property_id == sold
    # 公开种子命令可以在升级后补齐新场景，旧方案及已成交房源保持原样。
    tradeoff = env.ref("stock_allocation_workbench.seed_batch_tradeoff")
    assert (tradeoff.sku, tradeoff.available_qty, len(tradeoff.demand_ids)) == ("FILTER-X3", 80, 4)
    env["res.lang"]._activate_lang("zh_CN")
    env["ir.module.module"].search([
        ("name", "in", ("estate_desk", "estate_practice", "stock_allocation_workbench")),
    ])._update_translations(filter_lang=["zh_CN"], overwrite=True)
    env["res.users"].search([("login", "in", ("estate.agent.b", "allocation.demo.peer"))]).write({
        "lang": "zh_CN",
    })
    env.cr.commit()
    print("Upgrade verified the historical FIFO approval, 12 units and sale source offer.")
else:
    raise ValueError(f"Unknown verification phase: {phase}")

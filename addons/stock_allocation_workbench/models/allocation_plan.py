from odoo import api, fields, models


class AllocationPlan(models.Model):
    _name = "allocation.plan"
    _description = "库存分配方案"
    _rec_name = "display_label"
    _order = "id desc"

    batch_id = fields.Many2one(
        "allocation.batch", string="分配批次", required=True, ondelete="cascade", index=True, readonly=True,
    )
    strategy = fields.Selection(
        [("fifo", "先到先分"), ("due", "优先级与承诺日期")], string="选定策略", required=True, readonly=True,
    )
    state = fields.Selection(
        [("submitted", "待审批"), ("approved", "已采用"), ("superseded", "已被替代")],
        string="状态", required=True, default="submitted", readonly=True, index=True,
    )
    revision = fields.Integer(string="输入版本", required=True, readonly=True)
    batch_revision = fields.Integer(related="batch_id.revision", string="当前输入版本")
    reason = fields.Text(string="提交理由", required=True, readonly=True)
    algorithm_version = fields.Char(string="算法版本", required=True, readonly=True)
    submitted_by = fields.Many2one("res.users", string="提交人", required=True, readonly=True, ondelete="restrict")
    approved_by = fields.Many2one("res.users", string="审批人", readonly=True, ondelete="restrict")
    approved_at = fields.Datetime(string="审批时间", readonly=True)
    # 这两列保存双方案比较与展示快照；规范化的逐单明细提供原生视图。
    totals_snapshot = fields.Json(string="汇总快照", readonly=True)
    rows_snapshot = fields.Json(string="比较快照", readonly=True)
    line_ids = fields.One2many("allocation.plan.line", "plan_id", string="采用策略明细", readonly=True)
    display_label = fields.Char(
        string="方案名称", compute="_compute_display_label",
    )

    @api.depends("strategy", "revision")
    def _compute_display_label(self):
        for plan in self:
            label = dict(plan._fields["strategy"].selection).get(plan.strategy, "")
            plan.display_label = f"{label} · 版本 {plan.revision}"

    def init(self):
        # 数据库再保证同一个真实批次只能有一个已采用快照。
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS allocation_one_approved_plan_per_batch
                ON allocation_plan (batch_id) WHERE state = 'approved'
        """)

    def action_approve(self):
        self.ensure_one()
        self.check_access("read")
        self.batch_id.action_approve_plan(self.id)
        # 原生表单运行按钮后重新读取，展示真实审批人、时间和状态。
        return {"type": "ir.actions.client", "tag": "reload"}


class AllocationPlanLine(models.Model):
    _name = "allocation.plan.line"
    _description = "库存分配方案明细"
    _rec_name = "reference"
    _order = "rank, id"

    plan_id = fields.Many2one(
        "allocation.plan", required=True, ondelete="cascade", string="分配方案", readonly=True, index=True,
    )
    # 来源需求可在开放阶段删除；独立的快照列仍保存当时输入。
    demand_id = fields.Many2one("allocation.demand", string="来源需求", ondelete="set null", readonly=True)
    reference = fields.Char(string="订单号", required=True, readonly=True)
    partner_name = fields.Char(string="客户名称快照", required=True, readonly=True)
    promised_date = fields.Date(string="承诺日期", required=True, readonly=True)
    ordered_at = fields.Datetime(string="下单时间", required=True, readonly=True)
    quantity = fields.Integer(string="需求量", required=True, readonly=True)
    priority = fields.Integer(string="优先级", readonly=True)
    rank = fields.Integer(string="分配顺位", required=True, readonly=True)
    allocated_qty = fields.Integer(string="分配量", readonly=True)
    shortage = fields.Integer(string="缺口", readonly=True)
    remaining_qty = fields.Integer(string="分配后剩余库存", readonly=True)

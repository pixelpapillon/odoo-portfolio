from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .proof import SNAPSHOT_SCHEMA, verify_snapshot


class AllocationPlan(models.Model):
    _name = "allocation.plan"
    _description = "Stock Allocation Plan"
    _rec_name = "display_label"
    _order = "id desc"

    batch_id = fields.Many2one(
        "allocation.batch", string="Allocation Batches", required=True, ondelete="cascade", index=True, readonly=True,
    )
    company_id = fields.Many2one(related="batch_id.company_id", string="Company")
    strategy = fields.Selection(
        [("fifo", "First ordered, first served"), ("due", "Earliest delivery first"), ("complete", "Most complete orders")],
        string="Selected Strategy", required=True, readonly=True,
    )
    state = fields.Selection(
        [("submitted", "Awaiting Approval"), ("approved", "Adopted"), ("superseded", "Superseded")],
        string="Status", required=True, default="submitted", readonly=True, index=True,
    )
    revision = fields.Integer(string="Input revision", required=True, readonly=True)
    batch_revision = fields.Integer(related="batch_id.revision", string="Current Input Revision")
    reason = fields.Text(string="Submission Reason", required=True, readonly=True)
    algorithm_version = fields.Char(string="Algorithm Version", required=True, readonly=True)
    submitted_by = fields.Many2one("res.users", string="Submitted By", required=True, readonly=True, ondelete="restrict")
    approved_by = fields.Many2one("res.users", string="Approved By", readonly=True, ondelete="restrict")
    approved_at = fields.Datetime(string="Approval Time", readonly=True)
    # 这两列保存同版策略比较与展示快照；规范化的逐单明细提供原生视图。
    snapshot_schema = fields.Integer(string="Snapshot Schema", readonly=True)
    snapshot_inputs = fields.Json(string="Frozen Inputs", readonly=True)
    snapshot_digest = fields.Char(string="Evidence SHA-256", readonly=True)
    totals_snapshot = fields.Json(string="Summary Snapshot", readonly=True)
    rows_snapshot = fields.Json(string="Comparison Snapshot", readonly=True)
    line_ids = fields.One2many("allocation.plan.line", "plan_id", string="Adopted Strategy Lines", readonly=True)
    display_label = fields.Char(
        string="Plan Name", compute="_compute_display_label",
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

    @api.model_create_multi
    def create(self, vals_list):
        # 只有已校验批次、策略和版本的内部提交路径可以生成快照。
        if not self.env.su:
            raise AccessError(_("Submit plans through the Allocation Workbench."))
        return super().create(vals_list)

    def write(self, values):
        # 即使日后有人修改 ACL，普通 ORM 写入也不能覆盖方案历史。
        self.check_access("write")
        raise UserError(_("Plan snapshots are read-only. Use the approval actions."))

    @api.ondelete(at_uninstall=False)
    def _retain_snapshot(self):
        if self:
            raise UserError(_("The approval history retains the plan snapshot."))

    def _record_approval(self, approver, approved_at):
        # 批次方法先完成审批人、记录范围、行锁和版本校验。
        return super(AllocationPlan, self.sudo()).write({
            "state": "approved", "approved_by": approver, "approved_at": approved_at,
        })

    def _mark_superseded(self):
        return super(AllocationPlan, self.sudo()).write({"state": "superseded"})

    def get_snapshot_verification(self):
        self.ensure_one()
        self.check_access("read")
        if not (self.snapshot_schema or self.snapshot_inputs or self.snapshot_digest):
            return {"status": "legacy", "code": "no_certificate"}
        inputs = self.snapshot_inputs
        if (self.snapshot_schema != SNAPSHOT_SCHEMA or not isinstance(inputs, dict)
                or not isinstance(inputs.get("batch"), dict)):
            return {"status": "invalid", "code": "snapshot_schema"}
        meta = inputs["batch"]
        if (inputs.get("algorithm_version") != self.algorithm_version or meta.get("id") != self.batch_id.id
                or meta.get("company_id") != self.company_id.id or meta.get("revision") != self.revision):
            return {"status": "invalid", "code": "metadata_mismatch"}
        issue = verify_snapshot(inputs, self.totals_snapshot, self.rows_snapshot, self.strategy, self.snapshot_digest)
        if not issue and not self._snapshot_lines_match():
            issue = "normalized_lines"
        return {"status": "invalid" if issue else "verified", "code": issue or "ok"}

    def _snapshot_lines_match(self):
        def signature(row, strategy):
            return (
                row[strategy + "_rank"], row["reference"], row["partner"], row["quantity"],
                row["promised_date"], row["ordered_at"], row["priority"], row[strategy],
                row[strategy + "_shortage"], row[strategy + "_remaining"],
            )

        inputs_by_rank = {row[self.strategy + "_rank"]: row["id"] for row in self.rows_snapshot}
        if any(line.demand_id and line.demand_id.id != inputs_by_rank.get(line.rank) for line in self.line_ids):
            return False
        saved = sorted(signature(row, self.strategy) for row in self.rows_snapshot)
        normalized = sorted(
            (
                line.rank, line.reference, line.partner_name, line.quantity, fields.Date.to_string(line.promised_date),
                fields.Datetime.to_string(line.ordered_at), line.priority, line.allocated_qty,
                line.shortage, line.remaining_qty,
            )
            for line in self.line_ids
        )
        return saved == normalized

    def action_verify_snapshot(self):
        result = self.get_snapshot_verification()
        messages = {
            "verified": (_("Frozen inputs, allocation and optimality evidence verified."), "success"),
            "legacy": (_("Legacy snapshot preserved. It predates the verifiable evidence format."), "warning"),
            "invalid": (_("Evidence verification failed (%s).", result["code"]), "danger"),
        }
        message, level = messages[result["status"]]
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"message": message, "type": level, "sticky": level == "danger"},
        }

    def action_approve(self):
        self.ensure_one()
        self.check_access("read")
        self.batch_id.action_approve_plan(self.id)
        # 原生表单运行按钮后重新读取，展示真实审批人、时间和状态。
        return {"type": "ir.actions.client", "tag": "reload"}


class AllocationPlanLine(models.Model):
    _name = "allocation.plan.line"
    _description = "Stock Allocation Plan Line"
    _rec_name = "reference"
    _order = "rank, id"

    plan_id = fields.Many2one(
        "allocation.plan", required=True, ondelete="cascade", string="Allocation Plan", readonly=True, index=True,
    )
    company_id = fields.Many2one(related="plan_id.batch_id.company_id", string="Company")
    # 来源需求可在开放阶段删除；独立的快照列仍保存当时输入。
    demand_id = fields.Many2one("allocation.demand", string="Source Demand", ondelete="set null", readonly=True)
    reference = fields.Char(string="Order Reference", required=True, readonly=True)
    partner_name = fields.Char(string="Customer Name Snapshot", required=True, readonly=True)
    promised_date = fields.Date(string="Promised Date", required=True, readonly=True)
    ordered_at = fields.Datetime(string="Order Time", required=True, readonly=True)
    quantity = fields.Integer(string="Requested Quantity", required=True, readonly=True)
    priority = fields.Integer(string="Priority", readonly=True)
    rank = fields.Integer(string="Allocation Rank", required=True, readonly=True)
    allocated_qty = fields.Integer(string="Allocated Quantity", readonly=True)
    shortage = fields.Integer(string="Shortage", readonly=True)
    remaining_qty = fields.Integer(string="Stock Remaining After Allocation", readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_("The system writes plan line snapshots."))
        return super().create(vals_list)

    def write(self, values):
        self.check_access("write")
        raise UserError(_("Plan line snapshots are read-only."))

    @api.ondelete(at_uninstall=False)
    def _retain_snapshot_line(self):
        if self:
            raise UserError(_("The approval history retains the plan lines."))

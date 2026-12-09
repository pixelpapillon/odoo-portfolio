from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL

from .allocation import ALGORITHM_VERSION, STRATEGIES, compare_allocation


class AllocationBatch(models.Model):
    _name = "allocation.batch"
    _description = "缺货分配批次"
    _order = "id desc"

    name = fields.Char(string="批次名称", required=True)
    sku = fields.Char(string="商品 SKU", required=True, index=True)
    warehouse = fields.Char(string="库存来源", required=True)
    available_qty = fields.Integer(string="可分配库存", required=True, default=0)
    owner_id = fields.Many2one(
        "res.users", string="负责人", required=True, ondelete="restrict",
        default=lambda self: self.env.user, index=True, domain=[("share", "=", False)],
    )
    revision = fields.Integer(string="输入版本", readonly=True, default=1, required=True, copy=False)
    submission_sequence = fields.Integer(readonly=True, default=0, copy=False)
    state = fields.Selection(
        [("open", "规划中"), ("approved", "已采用")],
        string="状态", readonly=True, required=True, default="open", copy=False, index=True,
    )
    demand_ids = fields.One2many("allocation.demand", "batch_id", string="订单需求", copy=False)
    plan_ids = fields.One2many("allocation.plan", "batch_id", string="方案履历", readonly=True, copy=False)
    approved_plan_id = fields.Many2one(
        "allocation.plan", string="采用方案", readonly=True, ondelete="restrict", copy=False,
    )

    _workflow_fields = frozenset({"state", "revision", "submission_sequence", "approved_plan_id", "plan_ids"})
    _sql_constraints = [
        ("allocation_available_nonnegative", "CHECK (available_qty >= 0)", "可分配库存不能小于零。"),
        ("allocation_revision_positive", "CHECK (revision >= 1)", "输入版本必须为正数。"),
    ]

    @api.model
    def _is_manager(self):
        return self.env.is_superuser() or self.env.user.has_group(
            "stock_allocation_workbench.group_allocation_manager"
        )

    @api.model
    def _check_manager(self):
        # 隐藏窗口按钮之外，RPC 和脚本入口也核实经理身份。
        if not self._is_manager():
            raise AccessError(_("只有分配审批人可以执行此操作。"))

    @api.constrains("name", "sku", "warehouse")
    def _check_stock_labels(self):
        for batch in self:
            if any(not (value or "").strip() for value in (batch.name, batch.sku, batch.warehouse)):
                raise ValidationError(_("批次名称、商品 SKU 和库存来源不能为空白。"))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        default_owner = self.default_get(["owner_id"]).get("owner_id")
        prepared = []
        for values in vals_list:
            if self._workflow_fields.intersection(values):
                raise UserError(_("新批次会从版本 1 的规划状态开始。"))
            if values.get("owner_id", default_owner) != self.env.uid:
                self._check_manager()
            # 覆盖上下文中的工作流预填，避免通过 default_state 建立假审批记录。
            prepared.append(dict(values, state="open", revision=1, submission_sequence=0, approved_plan_id=False, plan_ids=[]))
        return super().create(prepared)

    def write(self, values):
        if self._workflow_fields.intersection(values):
            raise UserError(_("请用工作台的业务按钮提交或批准方案。"))
        if "owner_id" in values:
            self._check_manager()
        if not values:
            return super().write(values)
        self._lock_open()
        result = super().write(values)
        if values.keys() - {"demand_ids"}:
            self._bump_revision()  # One2many 需求变更由子模型负责计入版本。
        return result

    def _lock_batches(self):
        # 检查当前人能写这些批次，再按 ID 取得事务级行锁。
        self.check_access("write")
        if not self:
            return
        self.flush_recordset(["revision", "submission_sequence", "state", "owner_id", "approved_plan_id"])
        self.env.cr.execute(SQL(
            "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR UPDATE",
            SQL.identifier(self._table), tuple(self.ids),
        ))
        # 清掉加锁前的 ORM 缓存，并复核可能已变更的记录归属。
        self.invalidate_recordset(["revision", "submission_sequence", "state", "owner_id", "approved_plan_id", "demand_ids", "plan_ids"])
        self.check_access("write")

    def _lock_open(self):
        self._lock_batches()
        if any(batch.state != "open" for batch in self):
            raise UserError(_("已采用的批次已冻结，不能修改它的输入。"))

    def _bump_revision(self):
        # 调用者已持批次锁；写父行也使并发提交能触发 PostgreSQL 的版本冲突与重试。
        for batch in self:
            super(AllocationBatch, batch).write({"revision": batch.revision + 1})

    @api.ondelete(at_uninstall=False)
    def _unlink_unsubmitted_batch(self):
        self._lock_open()
        if any(batch.plan_ids for batch in self):
            raise UserError(_("已提交方案的批次需保留审批履历，不能删除。"))

    def _comparison(self):
        self.ensure_one()
        # 当前读取权限在公开入口检查；比较策略不通过 sudo 扩大业务数据范围。
        demands = [
            {
                "id": demand.id,
                "reference": demand.reference,
                "partner": demand.partner_id.display_name or str(demand.partner_id.id),
                "promised_date": fields.Date.to_string(demand.promised_date),
                "ordered_at": fields.Datetime.to_string(demand.ordered_at),
                "quantity": demand.quantity,
                "priority": demand.priority,
            }
            for demand in self.demand_ids
        ]
        return compare_allocation(demands, self.available_qty)

    def get_workbench(self):
        self.ensure_one()
        self.check_access("read")
        # 已采用批次返回冻结值，联系人日后改名也不会改写批准当时的展示。
        plan = self.approved_plan_id
        if plan:
            totals = plan.totals_snapshot
            rows = plan.rows_snapshot
        else:
            totals, rows = self._comparison()
        return {
            "batch": {
                "id": self.id, "name": self.name, "sku": self.sku, "warehouse": self.warehouse,
                "available_qty": self.available_qty, "state": self.state, "revision": self.revision,
                "can_approve": self._is_manager(), "approved_plan_id": plan.id or False,
            },
            "totals": totals,
            "rows": rows,
            "algorithm_version": plan.algorithm_version if plan else ALGORITHM_VERSION,
            "strategy_codes": list(STRATEGIES if "complete_complete" in totals else STRATEGIES[:2]),
            "plans": [
                {
                    "id": candidate.id, "strategy": candidate.strategy, "state": candidate.state,
                    "revision": candidate.revision, "reason": candidate.reason,
                    "submitted_by": candidate.submitted_by.display_name,
                    "submitted_at": fields.Datetime.to_string(candidate.create_date),
                    "approved_by": candidate.approved_by.display_name or False,
                    "approved_at": fields.Datetime.to_string(candidate.approved_at),
                    "algorithm_version": candidate.algorithm_version,
                }
                for candidate in self.plan_ids.sorted("id", reverse=True)
            ],
        }

    def action_submit_plan(self, strategy, expected_revision, reason, expected_algorithm_version=None):
        self.ensure_one()
        if strategy not in STRATEGIES:
            raise UserError(_("请选择支持的分配策略。"))
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
            raise ValidationError(_("请填写不超过 500 字的方案理由。"))
        self._lock_open()
        if type(expected_revision) is not int or expected_revision != self.revision:
            raise UserError(_("输入已经更新，请刷新后重新比较并提交。"))
        if expected_algorithm_version is not None and expected_algorithm_version != ALGORITHM_VERSION:
            raise UserError(_("分配算法已更新，请刷新后按新版结果重新提交。"))
        if not self.demand_ids:
            raise UserError(_("至少录入一条订单需求后才能提交方案。"))

        reason = reason.strip()
        # 同人原样重发可安全取得首次方案。改变理由或策略仍保留独立审批记录。
        previous = self.env["allocation.plan"].search([
            ("batch_id", "=", self.id), ("state", "=", "submitted"),
            ("revision", "=", self.revision), ("strategy", "=", strategy),
            ("algorithm_version", "=", ALGORITHM_VERSION),
            ("submitted_by", "=", self.env.uid), ("reason", "=", reason),
        ], limit=1)
        if previous:
            return previous.id
        totals, rows = self._comparison()
        # 提交也更改父行，审批事务才能重试并看见新加入的竞争方案。
        super().write({"submission_sequence": self.submission_sequence + 1})
        checked_user = self.env.uid  # 先记录实际操作者，再用受限写入生成只读履历。
        return self.env["allocation.plan"].sudo().create({
            "batch_id": self.id,
            "strategy": strategy,
            "revision": self.revision,
            "reason": reason,
            "algorithm_version": ALGORITHM_VERSION,
            "submitted_by": checked_user,
            "totals_snapshot": totals,
            "rows_snapshot": rows,
            "line_ids": [
                fields.Command.create({
                    "demand_id": row["id"],
                    "reference": row["reference"],
                    "partner_name": row["partner"],
                    "promised_date": row["promised_date"],
                    "ordered_at": row["ordered_at"],
                    "quantity": row["quantity"],
                    "priority": row["priority"],
                    "rank": row[strategy + "_rank"],
                    "allocated_qty": row[strategy],
                    "shortage": row["quantity"] - row[strategy],
                    "remaining_qty": row[strategy + "_remaining"],
                })
                for row in rows
            ],
        }).id

    def action_approve_plan(self, plan_id):
        self.ensure_one()
        self._check_manager()
        if type(plan_id) is not int:
            raise UserError(_("请选择有效的已提交方案。"))
        self._lock_batches()
        plan = self.env["allocation.plan"].search([("id", "=", plan_id), ("batch_id", "=", self.id)])
        if not plan:
            raise UserError(_("方案不属于当前批次。"))
        if self.state == "approved":
            if self.approved_plan_id == plan:
                return plan.id  # 重发同一确认时，保留原批准人、时间与审计结果。
            raise UserError(_("此批次已采用其他方案。"))
        if plan.state != "submitted" or plan.revision != self.revision:
            raise UserError(_("该方案的输入版本已过期，请重新提交当前版本。"))

        approver = self.env.uid
        approved_at = fields.Datetime.now()
        # 批次权限和经理身份已通过检查，只在内部修改只读的审核履历。
        plan._record_approval(approver, approved_at)
        (self.plan_ids - plan).filtered(lambda candidate: candidate.state == "submitted")._mark_superseded()
        super().write({"state": "approved", "approved_plan_id": plan.id})
        return plan.id

    def action_open_workbench(self):
        self.ensure_one()
        self.check_access("read")
        action = self.env["ir.actions.actions"]._for_xml_id(
            "stock_allocation_workbench.action_allocation_workbench"
        )
        action["params"] = {"batchId": self.id}
        action["context"] = dict(self.env.context, active_id=self.id, active_model=self._name)
        return action

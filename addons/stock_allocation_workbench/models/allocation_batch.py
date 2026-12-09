from uuid import UUID

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL, clean_context

from .allocation import ALGORITHM_VERSION, STRATEGIES, PreparedAllocation
from .proof import SNAPSHOT_SCHEMA, canonical_digest, seal_snapshot


class AllocationBatch(models.Model):
    _name = "allocation.batch"
    _description = "Allocation Batch"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Batch Name", required=True)
    sku = fields.Char(string="Product SKU", required=True, index=True)
    warehouse = fields.Char(string="Stock Source", required=True)
    available_qty = fields.Integer(string="Available Stock", required=True, default=0)
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, default=lambda self: self.env.company,
        ondelete="restrict", index=True,
    )
    owner_id = fields.Many2one(
        "res.users", string="Owner", required=True, ondelete="restrict",
        default=lambda self: self.env.user, index=True, domain=[("share", "=", False)], check_company=True,
    )
    revision = fields.Integer(string="Input revision", readonly=True, default=1, required=True, copy=False)
    submission_sequence = fields.Integer(readonly=True, default=0, copy=False)
    state = fields.Selection(
        [("open", "In Planning"), ("approved", "Adopted")],
        string="Status", readonly=True, required=True, default="open", copy=False, index=True,
    )
    demand_ids = fields.One2many("allocation.demand", "batch_id", string="Order Demand", copy=False)
    plan_ids = fields.One2many("allocation.plan", "batch_id", string="Plan History", readonly=True, copy=False)
    approved_plan_id = fields.Many2one(
        "allocation.plan", string="Adopted Plan", readonly=True, ondelete="restrict", copy=False,
    )

    _workflow_fields = frozenset({"state", "revision", "submission_sequence", "approved_plan_id", "plan_ids"})
    _sql_constraints = [
        ("allocation_available_nonnegative", "CHECK (available_qty >= 0)", "Available stock cannot be negative."),
        ("allocation_revision_positive", "CHECK (revision >= 1)", "The input revision must be positive."),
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
            raise AccessError(_("Only an allocation approver can perform this action."))

    @api.constrains("name", "sku", "warehouse")
    def _check_stock_labels(self):
        for batch in self:
            if any(not (value or "").strip() for value in (batch.name, batch.sku, batch.warehouse)):
                raise ValidationError(_("Enter a batch name, product SKU and stock source."))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        defaults = self.default_get(["owner_id", "company_id"])
        prepared = []
        for values in vals_list:
            if self._workflow_fields.intersection(values):
                raise UserError(_("New batches begin in planning at revision 1."))
            company_id = values.get("company_id", defaults.get("company_id"))
            if type(company_id) is not int or company_id not in self.env.companies.ids:
                raise AccessError(_("Select a company you are allowed to use."))
            if values.get("owner_id", defaults.get("owner_id")) != self.env.uid:
                self._check_manager()
            # 覆盖上下文中的工作流预填，避免通过 default_state 建立假审批记录。
            prepared.append(dict(
                values, company_id=company_id, state="open", revision=1,
                submission_sequence=0, approved_plan_id=False, plan_ids=[],
            ))
        return super().create(prepared)

    def write(self, values):
        if self._workflow_fields.intersection(values):
            raise UserError(_("Submit or approve a plan using the workbench actions."))
        if "company_id" in values:
            raise UserError(_("The company of an existing batch cannot change. Create a separate batch in the target company."))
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
            raise UserError(_("Inputs are frozen after adopting a plan."))

    def _bump_revision(self):
        # 调用者已持批次锁；写父行也使并发提交能触发 PostgreSQL 的版本冲突与重试。
        for batch in self:
            super(AllocationBatch, batch).write({"revision": batch.revision + 1})

    @api.ondelete(at_uninstall=False)
    def _unlink_unsubmitted_batch(self):
        self._lock_open()
        if any(batch.plan_ids for batch in self):
            raise UserError(_("Batches with submitted plans must retain the approval history."))

    def _allocation_demands(self):
        self.ensure_one()
        # 使用客户登记名，避免把界面上下文附带的地址、邮箱及税号写进履历。
        return [
            {
                "id": demand.id,
                "reference": demand.reference,
                "partner": demand.partner_id.name or str(demand.partner_id.id),
                "promised_date": fields.Date.to_string(demand.promised_date),
                "ordered_at": fields.Datetime.to_string(demand.ordered_at),
                "quantity": demand.quantity,
                "priority": demand.priority,
            }
            for demand in self.demand_ids
        ]

    def _comparison(self):
        return PreparedAllocation(self._allocation_demands()).quote(self.available_qty)

    def _snapshot_source(self):
        """可选业务模块可提供经过归一化的输入来源；只应返回稳定的 JSON 值。"""
        self.ensure_one()
        return {"kind": "manual"}

    def _snapshot_inputs(self, demands):
        self.ensure_one()
        return {
            "schema": SNAPSHOT_SCHEMA,
            "algorithm_version": ALGORITHM_VERSION,
            "batch": {
                "id": self.id, "revision": self.revision, "company_id": self.company_id.id,
                "name": self.name, "sku": self.sku, "warehouse": self.warehouse,
                "available_qty": self.available_qty, "unit": "whole_unit",
            },
            "source": self._snapshot_source(),
            "demands": sorted(demands, key=lambda demand: demand["id"]),
        }

    def quote_supply(self, available_qty, expected_revision, expected_algorithm_version):
        """仅改变库存件数，复用需求队列重算，并返回相对当前库存的订单变动。"""
        self.ensure_one()
        self.check_access("read")
        if self.state != "open" or expected_revision != self.revision or expected_algorithm_version != ALGORITHM_VERSION:
            raise UserError(_("The batch or algorithm changed. Refresh the preview."))
        if type(available_qty) is not int or not 0 <= available_qty <= 2_147_483_647:
            raise ValidationError(_("The simulated stock must be an integer between 0 and 2,147,483,647."))
        prepared = PreparedAllocation(self._allocation_demands())
        baseline_totals, baseline = prepared.quote(self.available_qty)
        totals, rows = prepared.quote(available_qty)
        before = {row["id"]: row for row in baseline}
        impacts = [self._supply_impact(row, before[row["id"]]) for row in rows]
        return {
            "available_qty": available_qty, "baseline_qty": self.available_qty, "revision": self.revision,
            "totals": totals, "baseline_totals": baseline_totals,
            "changes": [row for row in impacts if row["delta"]],
            "newly_complete": sum(row["full_change"] == 1 for row in impacts),
            "no_longer_complete": sum(row["full_change"] == -1 for row in impacts),
            "units_taken": sum(max(0, -row["delta"]) for row in impacts),
            "units_added": sum(max(0, row["delta"]) for row in impacts),
        }

    @api.model
    def _supply_impact(self, row, baseline):
        before, after = baseline["complete"], row["complete"]
        return {
            "id": row["id"], "reference": row["reference"], "before": before, "after": after,
            "delta": after - before,
            "full_change": int(after == row["quantity"]) - int(before == row["quantity"]),
        }

    def _request_result(self, action, request_key, payload):
        key = False
        if request_key is not None:
            try:
                key = str(UUID(request_key))
            except (TypeError, ValueError, AttributeError):
                raise ValidationError(_("The request identifier must be a valid UUID.")) from None
        # 调用者已经通过批次写权限与公司规则，并取得整个批次的事务锁。
        ledger = self.env["allocation.request"].with_context({}).sudo()
        values = {
            "batch_id": self.id, "actor_id": self.env.uid, "action": action,
            "request_key": key, "payload_digest": canonical_digest(payload),
        }
        if not key:
            return ledger, values, False
        existing = ledger.search([
            ("batch_id", "=", self.id), ("actor_id", "=", self.env.uid),
            ("action", "=", action), ("request_key", "=", key),
        ], limit=1)
        if existing and existing.payload_digest != values["payload_digest"]:
            raise UserError(_("This request identifier was used for a different operation. Use a new identifier."))
        return ledger, values, existing.plan_id.id

    def _finish_request(self, ledger, request_values, plan):
        if request_values["request_key"]:
            ledger.create(dict(request_values, plan_id=plan.id))
        return plan.id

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
                "company_id": self.company_id.id,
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
                    "snapshot_digest": candidate.snapshot_digest or False,
                }
                for candidate in self.plan_ids.sorted("id", reverse=True)
            ],
        }

    def action_submit_plan(self, strategy, expected_revision, reason, expected_algorithm_version=None, request_key=None):
        self.ensure_one()
        if strategy not in STRATEGIES:
            raise UserError(_("Choose a supported allocation strategy."))
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
            raise ValidationError(_("Enter a reason up to 500 characters long."))
        if type(expected_revision) is not int:
            raise ValidationError(_("The input revision must be an integer."))
        if expected_algorithm_version is not None and not isinstance(expected_algorithm_version, str):
            raise ValidationError(_("The algorithm version must be text."))
        reason = reason.strip()
        self._lock_batches()
        ledger, request, replay = self._request_result(
            "submit", request_key, [strategy, expected_revision, reason, expected_algorithm_version],
        )
        if replay:
            return replay
        if self.state != "open":
            raise UserError(_("This batch already has an adopted plan."))
        if expected_revision != self.revision:
            raise UserError(_("The inputs changed. Refresh the comparison before submitting."))
        if expected_algorithm_version is not None and expected_algorithm_version != ALGORITHM_VERSION:
            raise UserError(_("The allocation algorithm changed. Refresh and resubmit the updated results."))
        if not self.demand_ids:
            raise UserError(_("Add at least one order before submitting a plan."))

        # 旧调用保留待审批方案的内容去重；新请求键代表独立的提交意图。
        if request_key is None:
            previous = self.env["allocation.plan"].search([
                ("batch_id", "=", self.id), ("state", "=", "submitted"),
                ("revision", "=", self.revision), ("strategy", "=", strategy),
                ("algorithm_version", "=", ALGORITHM_VERSION),
                ("submitted_by", "=", self.env.uid), ("reason", "=", reason),
            ], limit=1)
            if previous:
                return previous.id

        demands = self._allocation_demands()
        totals, rows = PreparedAllocation(demands).quote(self.available_qty)
        inputs = self._snapshot_inputs(demands)
        digest = seal_snapshot(inputs, totals, rows, strategy)
        # 写父行使并发事务必须经过 PostgreSQL 重试并重新查请求履历。
        super().write({"submission_sequence": self.submission_sequence + 1})
        plan = self.env["allocation.plan"].with_context(clean_context(self.env.context)).sudo().create({
            "batch_id": self.id,
            "strategy": strategy,
            "revision": self.revision,
            "reason": reason,
            "algorithm_version": ALGORITHM_VERSION,
            "submitted_by": self.env.uid,
            "state": "submitted",
            "approved_by": False,
            "approved_at": False,
            "snapshot_schema": SNAPSHOT_SCHEMA,
            "snapshot_inputs": inputs,
            "snapshot_digest": digest,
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
        })
        return self._finish_request(ledger, request, plan)

    def action_approve_plan(self, plan_id, request_key=None):
        self.ensure_one()
        self._check_manager()
        if type(plan_id) is not int:
            raise UserError(_("Select a valid submitted plan."))
        self._lock_batches()
        ledger, request, replay = self._request_result("approve", request_key, [plan_id])
        if replay:
            return replay
        plan = self.env["allocation.plan"].search([("id", "=", plan_id), ("batch_id", "=", self.id)])
        if not plan:
            raise UserError(_("This plan belongs to a different batch."))
        if self.state == "approved":
            if self.approved_plan_id == plan:
                if request_key is not None:
                    super().write({"submission_sequence": self.submission_sequence + 1})
                return self._finish_request(ledger, request, plan)
            raise UserError(_("This batch already adopted a different plan."))
        if plan.state != "submitted" or plan.revision != self.revision:
            raise UserError(_("This plan uses an older input revision. Submit a plan for the current revision."))

        status = plan.get_snapshot_verification()["status"]
        if status == "invalid":
            raise UserError(_("The plan snapshot failed verification and cannot be adopted."))
        approver = self.env.uid
        approved_at = fields.Datetime.now()
        # 批次权限和经理身份已通过检查，只在内部修改只读的审核履历。
        plan._record_approval(approver, approved_at)
        (self.plan_ids - plan).filtered(lambda candidate: candidate.state == "submitted")._mark_superseded()
        super().write({"state": "approved", "approved_plan_id": plan.id})
        return self._finish_request(ledger, request, plan)

    def action_open_workbench(self):
        self.ensure_one()
        self.check_access("read")
        action = self.env["ir.actions.actions"]._for_xml_id(
            "stock_allocation_workbench.action_allocation_workbench"
        )
        action["params"] = {"batchId": self.id}
        action["context"] = dict(self.env.context, active_id=self.id, active_model=self._name)
        return action

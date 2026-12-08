from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AllocationDemand(models.Model):
    _name = "allocation.demand"
    _description = "批次订单需求"
    _rec_name = "reference"
    _order = "ordered_at, id"

    # 子表存储批次 ID；批次上的 One2many 由这个 Many2one 反查。
    batch_id = fields.Many2one(
        "allocation.batch", string="分配批次", required=True, ondelete="cascade", index=True,
    )
    batch_state = fields.Selection(related="batch_id.state", string="批次状态")
    reference = fields.Char(string="订单号", required=True)
    partner_id = fields.Many2one("res.partner", string="客户", required=True, ondelete="restrict")
    quantity = fields.Integer(string="需求量", required=True)
    ordered_at = fields.Datetime(string="下单时间", required=True, default=fields.Datetime.now)
    promised_date = fields.Date(string="承诺日期", required=True)
    priority = fields.Integer(string="优先级", required=True, default=0)

    _sql_constraints = [
        ("allocation_demand_positive", "CHECK (quantity > 0)", "需求量必须大于零。"),
        ("allocation_priority_nonnegative", "CHECK (priority >= 0)", "优先级不能小于零。"),
        ("allocation_reference_unique", "UNIQUE (batch_id, reference)", "同一批次内订单号必须唯一。"),
    ]

    @api.constrains("reference")
    def _check_reference(self):
        for demand in self:
            if not (demand.reference or "").strip():
                raise ValidationError(_("请填写实际订单号。"))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        default_batch = self.default_get(["batch_id"]).get("batch_id")
        batch_ids = {values.get("batch_id", default_batch) for values in vals_list}
        batches = self.env["allocation.batch"].browse(sorted(batch_id for batch_id in batch_ids if batch_id))
        # 父批次与操作共享锁，创建后也写父行以使提交时的旧事务刷新。
        batches._lock_open()
        records = super().create(vals_list)
        batches._bump_revision()
        return records

    def write(self, values):
        self.check_access("write")
        if "batch_id" in values:
            if any(demand.batch_id.id != values["batch_id"] for demand in self):
                raise UserError(_("已建立的订单需求不能迁到另一批次。请在目标批次重新录入。"))
            # 原批次重复传入时不需要再次写外键。
            values = {name: value for name, value in values.items() if name != "batch_id"}
        if not values:
            return super().write(values)
        batches = self.batch_id
        batches._lock_open()
        result = super().write(values)
        batches._bump_revision()
        return result

    def unlink(self):
        self.check_access("unlink")
        batches = self.batch_id
        batches._lock_open()
        result = super().unlink()
        batches._bump_revision()
        return result

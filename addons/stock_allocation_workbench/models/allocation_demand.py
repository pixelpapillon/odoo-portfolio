from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AllocationDemand(models.Model):
    _name = "allocation.demand"
    _description = "Batch Order Demand"
    _rec_name = "reference"
    _order = "ordered_at, id"
    _check_company_auto = True

    # 子表存储批次 ID；批次上的 One2many 由这个 Many2one 反查。
    batch_id = fields.Many2one(
        "allocation.batch", string="Allocation Batches", required=True, ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(related="batch_id.company_id", string="Company")
    batch_state = fields.Selection(related="batch_id.state", string="Batch Status")
    reference = fields.Char(string="Order Reference", required=True)
    partner_id = fields.Many2one("res.partner", string="Customer", required=True, ondelete="restrict", check_company=True)
    quantity = fields.Integer(string="Requested Quantity", required=True)
    ordered_at = fields.Datetime(string="Order Time", required=True, default=fields.Datetime.now)
    promised_date = fields.Date(string="Promised Date", required=True)
    priority = fields.Integer(string="Priority", required=True, default=0)

    _sql_constraints = [
        ("allocation_demand_positive", "CHECK (quantity > 0)", "The requested quantity must be greater than zero."),
        ("allocation_priority_nonnegative", "CHECK (priority >= 0)", "Priority cannot be negative."),
        ("allocation_reference_unique", "UNIQUE (batch_id, reference)", "Order references must be unique within a batch."),
    ]

    @api.constrains("reference")
    def _check_reference(self):
        for demand in self:
            if not (demand.reference or "").strip():
                raise ValidationError(_("Enter a valid order reference."))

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
                raise UserError(_("Existing demand cannot move to another batch. Create it again in the destination batch."))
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

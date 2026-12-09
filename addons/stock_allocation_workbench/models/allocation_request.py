from odoo import fields, models


class AllocationRequest(models.Model):
    """私有请求账本。业务方法取得批次锁并完成权限复核后才能创建。"""

    _name = "allocation.request"
    _description = "Allocation Request Receipt"

    batch_id = fields.Many2one("allocation.batch", required=True, ondelete="cascade", index=True)
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    action = fields.Selection([("submit", "Submit"), ("approve", "Approve")], required=True)
    request_key = fields.Char(required=True)
    payload_digest = fields.Char(required=True)
    plan_id = fields.Many2one("allocation.plan", required=True, ondelete="cascade")

    _sql_constraints = [
        ("request_once", "UNIQUE(batch_id, actor_id, action, request_key)", "Request receipt must be unique."),
    ]

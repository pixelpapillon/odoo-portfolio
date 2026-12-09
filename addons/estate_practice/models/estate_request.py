"""Receipts for completed property workflow requests."""

from odoo import fields, models


class EstateWorkflowRequest(models.Model):
    _name = "estate.workflow.request"
    _description = "Estate Workflow Request"
    _rec_name = "request_key"
    _order = "id desc"

    property_id = fields.Many2one("estate.property", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="property_id.company_id", store=True, index=True)
    offer_id = fields.Many2one("estate.property.offer", ondelete="restrict")
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    request_key = fields.Char(required=True, size=128)
    operation = fields.Selection([
        ("accept", "Accept Offer"), ("sold", "Mark Sold"), ("cancel", "Cancel Property"),
    ], required=True)

    _sql_constraints = [
        ("estate_request_unique", "UNIQUE (property_id, request_key)", "This request key already exists."),
    ]

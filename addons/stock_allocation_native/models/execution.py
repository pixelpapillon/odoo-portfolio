from math import isclose

from odoo import _, Command, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL


class AllocationPlan(models.Model):
    _inherit = "allocation.plan"

    native_execution_ids = fields.One2many("allocation.stock.execution", "plan_id", readonly=True)
    native_source = fields.Many2one(related="batch_id.native_warehouse_id")

    def _native_context(self):
        # Rebuild stock operations from the checked session instead of forwarding arbitrary form context.
        return {
            "allowed_company_ids": self.env.companies.ids,
            "lang": self.env.lang,
            "tz": self.env.user.tz,
        }

    def _lock_native_moves(self, moves):
        moves.check_access("write")
        moves.flush_recordset()
        self.env.cr.execute(SQL("SELECT id FROM stock_move WHERE id IN %s ORDER BY id FOR UPDATE", tuple(moves.ids)))
        moves.invalidate_recordset()
        moves.check_access("write")

    def _move_reserved_units(self, move):
        return move.product_uom._compute_quantity(move.quantity, move.product_id.uom_id, round=False)

    def _native_line_signature(self, move):
        return [{
            "id": line.id, "quantity": line.quantity, "uom_id": line.product_uom_id.id,
            "location_id": line.location_id.id, "destination_id": line.location_dest_id.id,
        } for line in move.move_line_ids.sorted("id")]

    def _reserve_move(self, move, units, demand_units):
        residual = self.env["stock.move"]
        product_uom = move.product_id.uom_id
        if units < demand_units:
            round_trip = move.product_uom._compute_quantity(
                product_uom._compute_quantity(units, move.product_uom, rounding_method="HALF-UP"),
                product_uom, round=False,
            )
            if not isclose(round_trip, units, rel_tol=0, abs_tol=1e-7):
                raise UserError(_("The approved partial quantity cannot be represented in the delivery unit."))
            # Reuse Odoo's backorder split primitive; the residual remains an ordinary pending delivery move.
            residual = self.env["stock.move"].create(move._split(demand_units - units))
            residual._action_confirm(merge=False)
            self.env.flush_all()
            if (
                not isclose(move.product_qty, units, rel_tol=0, abs_tol=1e-7)
                or not isclose(residual.product_qty, demand_units - units, rel_tol=0, abs_tol=1e-7)
                or residual.sale_line_id != move.sale_line_id
                or residual.picking_id != move.picking_id
                or residual.move_line_ids
            ):
                raise UserError(_("Odoo did not preserve the original delivery demand during the split."))
        move._action_assign()
        if not isclose(self._move_reserved_units(move), units, rel_tol=0, abs_tol=1e-7) or move.state != "assigned":
            raise UserError(_("Inventory changed during reservation. The execution was rolled back."))
        return {
            "move_id": move.id, "residual_move_id": residual.id,
            "source_move_number": move.id, "residual_move_number": residual.id, "reserved_qty": units,
            "line_signature": self._native_line_signature(move),
        }

    def action_execute_native(self):
        self.ensure_one()
        self.check_access("read")
        self.batch_id._check_native_operator()
        # Use the core lock first, then stock moves in increasing ID order.
        self.batch_id._lock_batches()
        self.invalidate_recordset(["state", "native_execution_ids"])
        if self.state != "approved" or self.batch_id.approved_plan_id != self:
            raise UserError(_("Only the approved plan for this batch can be executed."))
        existing = self.native_execution_ids
        if existing:
            return existing.id
        plan = self.with_context(self._native_context())
        with plan.env.cr.savepoint():
            return plan._reserve_approved_moves()

    def _reserve_approved_moves(self):
        batch = self.batch_id
        warehouse, product = batch.native_warehouse_id, batch.native_product_id
        source = (self.snapshot_inputs or {}).get("source") or {}
        if not warehouse or source.get("kind") != "odoo_stock" or self.get_snapshot_verification()["status"] != "verified":
            raise UserError(_("A verified snapshot with native delivery inputs is required."))
        expected_scope = {
            "company_id": batch.company_id.id, "warehouse_id": warehouse.id,
            "location_id": warehouse.lot_stock_id.id, "product_id": product.id, "uom_id": product.uom_id.id,
        }
        if any(source.get(field) != value for field, value in expected_scope.items()):
            raise UserError(_("The warehouse, location or product has changed since approval."))

        source_rows = source["moves"]
        moves = self.env["stock.move"].browse([row["move_id"] for row in source_rows])
        if not moves or len(moves) != len(set(moves.ids)) or moves.exists() != moves:
            raise UserError(_("One or more source deliveries are unavailable."))
        self._lock_native_moves(moves)
        canonical = batch._native_source_rows(warehouse, product, moves)
        by_demand = {}
        for source_row in source_rows:
            move_id, demand_id = source_row["move_id"], source_row["demand_id"]
            fields_only = {key: val for key, val in source_row.items() if key not in ("move_id", "demand_id")}
            if canonical[move_id] != fields_only:
                raise UserError(_("A delivery input changed after approval."))
            by_demand[demand_id] = source_row

        allocation = sorted(self.rows_snapshot, key=lambda row: row[f"{self.strategy}_rank"])
        total = sum(row[self.strategy] for row in allocation)
        if not total:
            raise UserError(_("The plan has no units to reserve."))
        if total > batch._available_native_units(warehouse, product):
            raise UserError(_("Not enough unreserved inventory remains for this approved plan."))

        execution_lines = []
        for row in allocation:
            units = row[self.strategy]
            if not units:
                continue
            item = by_demand[row["id"]]
            move = self.env["stock.move"].browse(item["move_id"])
            execution_lines.append(Command.create(self._reserve_move(move, units, item["quantity"])))

        return self.env["allocation.stock.execution"].sudo().with_context({}).create({
            "plan_id": self.id, "status": "reserved", "executed_by": self.env.uid,
            "released_by": False, "released_at": False, "line_ids": execution_lines,
        }).id

    def action_open_native_execution(self):
        execution = self.env["allocation.stock.execution"].browse(self.action_execute_native())
        return execution._window_action()


class AllocationStockExecution(models.Model):
    _name = "allocation.stock.execution"
    _description = "Approved allocation inventory execution"
    _rec_name = "plan_id"

    plan_id = fields.Many2one("allocation.plan", required=True, readonly=True, ondelete="restrict")
    batch_id = fields.Many2one(related="plan_id.batch_id", store=True, index=True)
    company_id = fields.Many2one(related="batch_id.company_id", store=True, index=True)
    status = fields.Selection([("reserved", "Reserved"), ("released", "Released")], required=True, readonly=True)
    executed_by = fields.Many2one("res.users", required=True, readonly=True, ondelete="restrict")
    released_by = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    released_at = fields.Datetime(readonly=True)
    line_ids = fields.One2many("allocation.stock.execution.line", "execution_id", readonly=True)
    _sql_constraints = [("native_once_per_plan", "UNIQUE(plan_id)", "An approved plan can only be executed once.")]

    def _window_action(self):
        self.ensure_one()
        self.check_access("read")
        return {
            "type": "ir.actions.act_window", "res_model": self._name,
            "res_id": self.id, "views": [(False, "form")], "target": "current",
        }

    def action_release(self):
        self.ensure_one()
        self.check_access("read")
        self.batch_id._check_native_operator()
        self.batch_id._lock_batches()
        self.invalidate_recordset(["status"])
        if self.status == "released":
            return self._window_action()

        plan = self.plan_id.with_context(self.plan_id._native_context())
        with plan.env.cr.savepoint():
            moves = self.line_ids.move_id.with_env(plan.env)
            if len(moves) != len(self.line_ids):
                raise UserError(_("An original delivery move no longer exists. Review this execution manually."))
            plan._lock_native_moves(moves)
            for line in self.line_ids:
                move = moves.browse(line.move_id.id)
                if move.picked or move.state != "assigned" or move.move_line_ids.filtered("picked") or (
                    plan._native_line_signature(move) != line.line_signature
                ):
                    raise UserError(_("A delivery has been picked, changed or shipped. Use the native warehouse workflow."))
            # Release only the exact operations persisted by this execution; keep any valid residual demand.
            moves._do_unreserve()
            if moves.move_line_ids:
                raise UserError(_("Odoo did not release all recorded reservations. The release was rolled back."))
            self.sudo().with_context({}).write({
                "status": "released", "released_by": self.env.uid, "released_at": fields.Datetime.now(),
            })
        return self._window_action()


class AllocationStockExecutionLine(models.Model):
    _name = "allocation.stock.execution.line"
    _description = "Native allocation execution line"
    _rec_name = "move_id"

    execution_id = fields.Many2one("allocation.stock.execution", required=True, readonly=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="execution_id.company_id", store=True, index=True)
    move_id = fields.Many2one("stock.move", readonly=True, ondelete="set null")
    residual_move_id = fields.Many2one("stock.move", readonly=True, ondelete="set null")
    source_move_number = fields.Integer(required=True, readonly=True)
    residual_move_number = fields.Integer(readonly=True)
    reserved_qty = fields.Integer(required=True, readonly=True)
    line_signature = fields.Json(required=True, readonly=True)

from math import floor, isfinite

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError


class AllocationBatch(models.Model):
    _inherit = "allocation.batch"

    native_warehouse_id = fields.Many2one("stock.warehouse", check_company=True, readonly=True, copy=False)
    native_product_id = fields.Many2one("product.product", check_company=True, readonly=True, copy=False)
    native_execution_ids = fields.One2many("allocation.stock.execution", "batch_id", readonly=True, copy=False)

    @api.model
    def _check_native_operator(self):
        self._check_manager()
        if not self.env.su and not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("Native inventory operations require an Inventory user."))

    @api.model_create_multi
    def create(self, vals_list):
        if any(values.get("native_warehouse_id") or values.get("native_product_id") for values in vals_list):
            self._check_native_operator()
        # A manual batch cannot inherit a source from a form default.
        prepared = [dict(values, native_warehouse_id=values.get("native_warehouse_id", False),
                         native_product_id=values.get("native_product_id", False)) for values in vals_list]
        return super().create(prepared)

    def write(self, values):
        if {"native_warehouse_id", "native_product_id"}.intersection(values):
            raise UserError(_("The native source cannot change. Import a new batch instead."))
        return super().write(values)

    @api.constrains("native_warehouse_id", "native_product_id", "company_id")
    def _check_native_source_pair(self):
        for batch in self:
            if bool(batch.native_warehouse_id) != bool(batch.native_product_id):
                raise UserError(_("A native batch requires both a warehouse and a product."))
            if batch.native_warehouse_id and batch.native_warehouse_id.company_id != batch.company_id:
                raise UserError(_("The source warehouse must belong to the batch company."))

    @api.model
    def _eligible_moves(self, warehouse, product):
        return [
            ("company_id", "=", warehouse.company_id.id),
            ("product_id", "=", product.id),
            ("picking_type_id", "=", warehouse.out_type_id.id),
            ("location_id", "=", warehouse.lot_stock_id.id),
            ("location_dest_id.usage", "=", "customer"),
            ("sale_line_id", "!=", False),
            ("state", "=", "confirmed"),
            ("picked", "=", False),
            ("move_orig_ids", "=", False),
            ("move_dest_ids", "=", False),
            ("procure_method", "=", "make_to_stock"),
        ]

    @api.model
    def _check_native_scope(self, warehouse, product):
        warehouse.check_access("read")
        product.check_access("read")
        warehouse.lot_stock_id.check_access("read")
        if warehouse.company_id not in self.env.companies or (
            product.company_id and product.company_id != warehouse.company_id
        ):
            raise AccessError(_("The product and the warehouse must be available in the active company."))
        if not product.is_storable or product.tracking != "none":
            raise UserError(_("Use an untracked inventory product for this execution workflow."))
        if warehouse.delivery_steps != "ship_only" or warehouse.out_type_id.reservation_method != "manual":
            raise UserError(_("Use a one-step warehouse with manual delivery reservation."))
        if warehouse.out_type_id.show_entire_packs:
            raise UserError(_("This workflow requires an operation type without whole-package transfers."))

    @api.model
    def _available_native_units(self, warehouse, product):
        # Use the same location scope as Odoo reservation. Only complete base units enter the planner.
        native_qty = self.env["stock.quant"].with_company(warehouse.company_id)._get_available_quantity(
            product, warehouse.lot_stock_id,
        )
        return max(0, floor(native_qty))

    @api.model
    def _move_input(self, move):
        # Convert without rounding. Sub-unit, tracked and routed lines need a different planning contract.
        quantity = move.product_uom._compute_quantity(
            move.product_uom_qty, move.product_id.uom_id, round=False,
        )
        units = round(quantity) if isfinite(quantity) else 0
        if units <= 0 or abs(quantity - units) > 1e-7:
            raise UserError(_("Delivery %(move)s is not an integer number of product units.", move=move.display_name))
        order = move.sale_line_id.order_id
        order.check_access("read")
        return {
            "reference": f"{order.name}:{move.id}",
            "partner_id": order.partner_id.id,
            "ordered_at": fields.Datetime.to_string(order.date_order),
            "promised_date": fields.Date.to_string(fields.Date.to_date(move.date_deadline or move.date)),
            "priority": int(move.priority),
            "quantity": units,
        }

    @api.model
    def _native_source_rows(self, warehouse, product, moves):
        self._check_native_scope(warehouse, product)
        moves.check_access("read")
        suitable = self.env["stock.move"].search(
            [("id", "in", moves.ids), *self._eligible_moves(warehouse, product)],
        )
        if set(suitable.ids) != set(moves.ids) or any(move.move_line_ids for move in moves):
            raise UserError(_("One of the deliveries changed or already has inventory operations. Import a fresh batch."))
        return {move.id: self._move_input(move) for move in moves.sorted("id")}

    def _snapshot_source(self):
        self.ensure_one()
        if not self.native_warehouse_id:
            return super()._snapshot_source()
        warehouse, product = self.native_warehouse_id, self.native_product_id
        demands = self.demand_ids
        moves = demands.native_move_id
        if len(demands) != len(moves):
            raise UserError(_("Every native demand must point to a different outgoing delivery move."))
        canonical = self._native_source_rows(warehouse, product, moves)
        if self.available_qty != self._available_native_units(warehouse, product):
            raise UserError(_("Native available inventory changed. Import a fresh batch."))
        if (self.sku, self.warehouse) != (product.default_code or str(product.id), warehouse.name):
            raise UserError(_("The display fields no longer match the native product and warehouse."))
        for demand in demands:
            values = {
                "reference": demand.reference, "partner_id": demand.partner_id.id,
                "ordered_at": fields.Datetime.to_string(demand.ordered_at),
                "promised_date": fields.Date.to_string(demand.promised_date),
                "priority": demand.priority, "quantity": demand.quantity,
            }
            if values != canonical[demand.native_move_id.id]:
                raise UserError(_("Imported demand no longer matches its delivery move. Import a fresh batch."))
        return {
            "kind": "odoo_stock", "company_id": self.company_id.id,
            "warehouse_id": warehouse.id, "location_id": warehouse.lot_stock_id.id,
            "product_id": product.id, "uom_id": product.uom_id.id,
            "moves": [{"move_id": demand.native_move_id.id, "demand_id": demand.id,
                       **canonical[demand.native_move_id.id]} for demand in demands.sorted("id")],
        }


class AllocationDemand(models.Model):
    _inherit = "allocation.demand"

    native_move_id = fields.Many2one("stock.move", check_company=True, readonly=True, ondelete="restrict", copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        if any(values.get("native_move_id") for values in vals_list):
            self.env["allocation.batch"]._check_native_operator()
        return super().create([dict(values, native_move_id=values.get("native_move_id", False)) for values in vals_list])

    def write(self, values):
        if "native_move_id" in values:
            raise UserError(_("An imported source delivery cannot be changed."))
        return super().write(values)


class AllocationStockImport(models.TransientModel):
    _name = "allocation.stock.import"
    _description = "Import outgoing deliveries for an allocation batch"

    warehouse_id = fields.Many2one("stock.warehouse", required=True)
    product_id = fields.Many2one("product.product", required=True)

    def action_import(self):
        self.ensure_one()
        batches = self.env["allocation.batch"]
        batches._check_native_operator()
        warehouse, product = self.warehouse_id, self.product_id
        batches._check_native_scope(warehouse, product)

        moves = self.env["stock.move"].search(batches._eligible_moves(warehouse, product), limit=501)
        if not moves:
            raise UserError(_("No eligible confirmed sales deliveries were found."))
        if len(moves) > 500:
            raise UserError(_("The native import is limited to 500 delivery moves per batch."))
        rows = batches._native_source_rows(warehouse, product, moves)
        batch = batches.create({
            "name": _("%(warehouse)s / %(product)s", warehouse=warehouse.name, product=product.name),
            "company_id": warehouse.company_id.id,
            "sku": product.default_code or str(product.id),
            "warehouse": warehouse.name,
            "available_qty": batches._available_native_units(warehouse, product),
            "native_warehouse_id": warehouse.id, "native_product_id": product.id,
            "demand_ids": [Command.create(dict(row, native_move_id=move_id)) for move_id, row in rows.items()],
        })
        return batch.action_open_workbench()

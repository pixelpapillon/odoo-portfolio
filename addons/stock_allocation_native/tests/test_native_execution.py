from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestNativeAllocationExecution(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = new_test_user(
            cls.env, login="allocation-inventory-operator",
            groups="stock.group_stock_manager,sales_team.group_sale_manager,stock_allocation_workbench.group_allocation_manager",
        )
        cls.reviewer = new_test_user(
            cls.env, login="allocation-non-inventory-manager",
            groups="stock_allocation_workbench.group_allocation_manager",
        )
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.warehouse.out_type_id.reservation_method = "manual"
        cls.unit = cls.env.ref("uom.product_uom_unit")
        cls.product = cls.env["product.product"].create({
            "name": "Inventory allocation test product", "type": "consu", "is_storable": True,
            "uom_id": cls.unit.id, "uom_po_id": cls.unit.id, "company_id": cls.env.company.id,
        })
        cls.customer = cls.env["res.partner"].create({"name": "Allocation test customer"})

    def _inventory(self, quantity):
        quant = self.env["stock.quant"].with_context(inventory_mode=True).create({
            "product_id": self.product.id, "location_id": self.warehouse.lot_stock_id.id,
            "inventory_quantity": quantity,
        })
        quant.action_apply_inventory()
        return quant

    def _delivery(self, quantity=2, uom=None):
        order = self.env["sale.order"].create({
            "warehouse_id": self.warehouse.id,
            "partner_id": self.customer.id,
            "order_line": [Command.create({
                "product_id": self.product.id, "product_uom": (uom or self.unit).id,
                "product_uom_qty": quantity, "price_unit": 42,
            })],
        })
        order.action_confirm()
        return order.picking_ids.move_ids

    def _plan(self):
        action = self.env["allocation.stock.import"].with_user(self.operator).create({
            "warehouse_id": self.warehouse.id, "product_id": self.product.id,
        }).action_import()
        batch = self.env["allocation.batch"].with_user(self.operator).browse(action["params"]["batchId"])
        plan_id = batch.action_submit_plan("fifo", batch.revision, "Verified sales shortage")
        batch.action_approve_plan(plan_id)
        return self.env["allocation.plan"].with_user(self.operator).browse(plan_id)

    def test_native_split_reserve_release_and_replay(self):
        quant = self._inventory(3)
        originals = self._delivery() | self._delivery()
        plan = self._plan()
        with self.assertRaises(AccessError):
            plan.with_user(self.reviewer).action_execute_native()
        execution_id = plan.action_execute_native()
        execution = self.env["allocation.stock.execution"].with_user(self.operator).browse(execution_id)
        self.assertEqual(plan.action_execute_native(), execution_id)
        self.assertEqual(sorted(execution.line_ids.mapped("reserved_qty")), [1, 2])
        self.assertEqual(originals.mapped("quantity"), [2, 1])
        [residual] = execution.line_ids.residual_move_id
        self.assertEqual((residual.product_uom_qty, residual.quantity), (1, 0))
        self.assertEqual((quant.quantity, quant.reserved_quantity), (3, 3))
        self.assertEqual(residual.sale_line_id, originals[1].sale_line_id)

        execution.action_release()
        execution.action_release()
        self.assertEqual(execution.status, "released")
        self.assertEqual(plan.action_execute_native(), execution_id)
        self.assertEqual((quant.quantity, quant.reserved_quantity), (3, 0))
        self.assertEqual(sum((originals | residual).mapped("product_uom_qty")), 4)

    def test_incomplete_native_reservation_rolls_back_every_write(self):
        quant = self._inventory(3)
        originals = self._delivery() | self._delivery()
        plan = self._plan()
        skipped = originals[1].id
        native_assign = type(originals)._action_assign

        def skip_last_move(moves, *args, **kwargs):
            if moves.ids != [skipped]:
                return native_assign(moves, *args, **kwargs)
            return None

        with patch.object(type(originals), "_action_assign", skip_last_move):
            with self.assertRaisesRegex(UserError, "rolled back"):
                plan.action_execute_native()
        self.assertFalse(plan.native_execution_ids)
        self.assertEqual(originals.mapped("product_uom_qty"), [2, 2])
        self.assertFalse(originals.move_line_ids)
        self.assertEqual(quant.reserved_quantity, 0)
        self.assertEqual(originals.picking_id.move_ids, originals)

    def test_move_change_and_move_unit_conversion(self):
        quant = self._inventory(12)
        move = self._delivery(1, self.env.ref("uom.product_uom_dozen"))
        plan = self._plan()
        self.assertEqual(plan.snapshot_inputs["source"]["moves"][0]["quantity"], 12)
        move.date_deadline = "2026-11-10 10:00:00"
        with self.assertRaisesRegex(UserError, "changed after approval"):
            plan.action_execute_native()
        self.assertFalse(plan.native_execution_ids)
        self.assertEqual(quant.reserved_quantity, 0)

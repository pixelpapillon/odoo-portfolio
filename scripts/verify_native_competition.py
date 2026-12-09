"""Two approved plans compete for native inventory in separate transactions."""

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api
from odoo.exceptions import UserError


def fixture(env):
    warehouse = env["stock.warehouse"].search([("company_id", "=", env.company.id)], limit=1)
    warehouse.out_type_id.reservation_method = "manual"
    unit = env.ref("uom.product_uom_unit")
    product = env["product.product"].create({
        "name": "Stock contention fixture", "type": "consu", "is_storable": True,
        "uom_id": unit.id, "uom_po_id": unit.id, "company_id": env.company.id,
    })
    customer = env["res.partner"].create({"name": "Stock contention customer"})
    quant = env["stock.quant"].with_context(inventory_mode=True).create({
        "product_id": product.id, "location_id": warehouse.lot_stock_id.id, "inventory_quantity": 3,
    })
    quant.action_apply_inventory()
    plans = []
    batches = env["allocation.batch"]
    for ordinal in (1, 2):
        order = env["sale.order"].create({
            "partner_id": customer.id, "company_id": env.company.id, "warehouse_id": warehouse.id,
            "order_line": [Command.create({
                "product_id": product.id, "product_uom": unit.id, "product_uom_qty": 2, "price_unit": 10,
            })],
        })
        order.action_confirm()
        move = order.picking_ids.move_ids
        move.ensure_one()
        demand = batches._move_input(move)
        batch = batches.create({
            "name": f"Contention fixture {ordinal}", "company_id": env.company.id,
            "sku": str(product.id), "warehouse": warehouse.name, "available_qty": 3,
            "native_warehouse_id": warehouse.id, "native_product_id": product.id,
            "demand_ids": [Command.create(dict(demand, native_move_id=move.id))],
        })
        plan_id = batch.action_submit_plan("fifo", batch.revision, "Exercise native contention")
        batch.action_approve_plan(plan_id)
        plans.append((plan_id, move.id))
    return quant.id, plans


def assert_approved_contenders(env):
    with env.registry.cursor() as setup_cr:
        quant_id, ((winner_id, first_move_id), (contender_id, second_move_id)) = fixture(
            api.Environment(setup_cr, SUPERUSER_ID, {})
        )

    with env.registry.cursor() as past_cr:
        past = api.Environment(past_cr, SUPERUSER_ID, {})
        contender = past["allocation.plan"].browse(contender_id)
        assert contender.state == "approved" and past["stock.quant"].browse(quant_id).reserved_quantity == 0
        with env.registry.cursor() as winner_cr:
            winner = api.Environment(winner_cr, SUPERUSER_ID, {})["allocation.plan"].browse(winner_id)
            assert winner.action_execute_native()
        try:
            contender.action_execute_native()
        except (SerializationFailure, UserError):
            past_cr.rollback()
        else:
            raise AssertionError("The stale transaction reserved stock for the losing plan.")

    with env.registry.cursor() as fresh_cr:
        fresh = api.Environment(fresh_cr, SUPERUSER_ID, {})
        contender = fresh["allocation.plan"].browse(contender_id)
        try:
            contender.action_execute_native()
        except UserError as error:
            assert "Not enough unreserved inventory" in str(error)
        else:
            raise AssertionError("The losing plan reserved stock after re-reading the inventory.")
        winner = fresh["allocation.plan"].browse(winner_id)
        assert winner.action_execute_native() == winner.native_execution_ids.id
        assert not contender.native_execution_ids
        quant = fresh["stock.quant"].browse(quant_id)
        assert (quant.quantity, quant.reserved_quantity) == (3, 2)
        assert fresh["stock.move"].browse([first_move_id, second_move_id]).mapped("quantity") == [2, 0]
    print("Native competing plans verified: one plan reserved two units, the other recorded no execution.")


if env.cr.dbname != "portfolio_native_stock" or env.registry.in_test_mode():
    raise RuntimeError("Use the disposable portfolio_native_stock database outside the transaction test proxy.")
assert_approved_contenders(env)

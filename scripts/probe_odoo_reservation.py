"""Exercise native delivery reservation without modifying any reservation fields."""

from odoo import Command

if env.cr.dbname != "portfolio_native_stock":
    raise RuntimeError("Use the isolated portfolio_native_stock database.")

company = env.company
warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
warehouse.ensure_one()
warehouse.out_type_id.reservation_method = "manual"
unit = env.ref("uom.product_uom_unit")
dozen = env.ref("uom.product_uom_dozen")
assert dozen._compute_quantity(1, unit) == 12

product = env["product.product"].create({
    "name": "Native reservation probe",
    "type": "consu",
    "is_storable": True,
    "uom_id": unit.id,
    "uom_po_id": unit.id,
    "company_id": company.id,
})
partner = env["res.partner"].create({"name": "Native reservation test partner"})

# Use the native counted-inventory workflow to put exactly three units on hand.
quant = env["stock.quant"].with_context(inventory_mode=True).create({
    "product_id": product.id,
    "location_id": warehouse.lot_stock_id.id,
    "inventory_quantity": 3,
})
quant.action_apply_inventory()
assert quant.quantity == 3 and quant.reserved_quantity == 0


def confirmed_delivery():
    order = env["sale.order"].create({
        "partner_id": partner.id,
        "company_id": company.id,
        "warehouse_id": warehouse.id,
        "order_line": [Command.create({
            "product_id": product.id, "product_uom": unit.id,
            "product_uom_qty": 2, "price_unit": 42,
        })],
    })
    order.action_confirm()
    delivery = order.picking_ids
    delivery.ensure_one()
    assert delivery.move_ids.sale_line_id == order.order_line
    return delivery


first = confirmed_delivery()
second = confirmed_delivery()
assert quant.reserved_quantity == 0
first.action_assign()
second.action_assign()
assert (first.move_ids.quantity, second.move_ids.quantity, quant.reserved_quantity) == (2, 1, 3)

# Retrying the native action on the partial delivery adds no quantity to a fully reserved location.
second.action_assign()
assert (first.move_ids.quantity, second.move_ids.quantity, quant.reserved_quantity) == (2, 1, 3)

# Release through Odoo, then reserve the originally missing unit for the second delivery.
first.do_unreserve()
second.action_assign()
assert (first.move_ids.quantity, second.move_ids.quantity, quant.reserved_quantity) == (0, 2, 2)
assert quant.quantity == 3 and product.uom_id == unit
print("Native reservation verified: stock 3, allocations 2+1, repeated assignment 2+1, release/reassign 0+2, physical stock unchanged.")

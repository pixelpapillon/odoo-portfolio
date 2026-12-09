{
    "name": "Allocation Workbench: Native Inventory",
    "version": "18.0.1.0.0",
    "category": "Inventory/Inventory",
    "summary": "Plan and execute approved allocations through Odoo sales deliveries",
    "license": "LGPL-3",
    "depends": ["stock_allocation_workbench", "sale_stock"],
    "data": [
        "security/native_security.xml",
        "security/ir.model.access.csv",
        "views/native_views.xml",
    ],
    "installable": True,
}

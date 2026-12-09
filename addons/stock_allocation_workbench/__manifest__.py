{
    # 显示在 Odoo Apps 和运行日志中的模块名称。
    "name": "Allocation Workbench",
    # 对齐 Odoo 18，后三段记录这个作品的版本。
    "version": "18.0.3.0.0",
    "category": "Operations",
    "summary": "Compare order allocations and completion bounds, explain differences and record approvals",
    "license": "LGPL-3",
    # 标准联系人和 Odoo Web 提供当前完整演示需要的运行环境。
    "depends": ["base", "web"],
    "data": [
        # 先装角色再导入可引用它们的 ACL。
        "security/allocation_security.xml",
        "security/ir.model.access.csv",
        # 先登记 Owl 客户端动作，再建立原生表单和应用菜单。
        "views/workbench_action.xml",
        "views/native_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            # Web 客户端加载交互逻辑、组件模板和分配界面样式。
            "stock_allocation_workbench/static/src/workbench.js",
            "stock_allocation_workbench/static/src/workbench.xml",
            "stock_allocation_workbench/static/src/workbench.scss",
        ],
    },
    # 作为可独立安装的应用显示。
    "application": True,
    "installable": True,
}

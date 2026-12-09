{
    # 在应用列表识别同一路径下的第二个 addon。
    "name": "Estate Desk",
    # 在模块说明中描述用户可直接完成的操作。
    "summary": "View appointments and offers awaiting approval",
    # 第一位版本对应运行目标 Odoo 18。
    "version": "18.0.1.1.0",
    # 模块在 Apps 按 Sales 归类，源码沿用业务模块的 LGPL 授权。
    "category": "Sales",
    "license": "LGPL-3",
    # 业务模块提供模型、权限、上级菜单和房源列表。web 提供 Owl Web 客户端。
    "depends": ["estate_practice", "web"],
    # 客户端动作和列表继承仍是服务器端登记的 XML 记录。
    "data": ["views/estate_desk_views.xml"],
    "assets": {
        # 已登录的 Odoo 后台加载 JS、Owl XML 模板和工作台样式。
        "web.assets_backend": [
            "estate_desk/static/src/estate_desk.js",  # 注册客户端动作与队列组件。
            "estate_desk/static/src/estate_desk.xml",  # 提供工作台和统计卡的模板。
            "estate_desk/static/src/property_state_field.js",  # 注册原生列表字段组件。
            "estate_desk/static/src/property_state_field.xml",  # 提供状态标签模板。
            "estate_desk/static/src/estate_desk.scss",  # 布局与可交互状态。
        ],
        # 只把 HOOT 测试文件加入测试资源包。
        "web.assets_unit_tests": ["estate_desk/static/tests/estate_desk.test.js"],
    },
    # 工作台作为已有房源应用里的子菜单安装。
    "application": False,
    # 允许通过 Odoo 的模块安装命令加载这一子模块。
    "installable": True,
}

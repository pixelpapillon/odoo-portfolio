{
    # 模块名称显示在 Apps 中，技术名取自 estate_practice 目录。
    "name": "Estate Management",
    # 提升旧练习模块版本，保留模型及已存在的 XML 外部 ID。
    "version": "18.0.1.2.0",
    "summary": "Manage property listings, visits, offers and sales",
    "category": "Real Estate",
    "license": "LGPL-3",
    # 用户、联系人、模型权限与窗口动作由 base 提供。
    "depends": ["base"],
    "data": [
        # 先定义用户组与记录规则，ACL 才能按外部 ID 引用组。
        "security/estate_groups.xml",
        "security/ir.model.access.csv",
        # 保留旧练习库的 XML 记录，再加载三种业务对象的界面。
        "data/estate_property_data.xml",
        "views/estate_property_views.xml",
        "views/estate_visit_views.xml",
        "views/estate_offer_views.xml",
        # 菜单项放最后，因为它会引用上面声明的动作。
        "views/estate_menus.xml",
    ],
    # 允许从 Apps 界面安装这个模块。
    "application": True,
}

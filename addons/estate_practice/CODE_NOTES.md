# 房产管理后端实现

[模块清单](__manifest__.py) 说明加载顺序。Odoo 导入 Python 模型，再按清单顺序加载组、ACL、数据、视图和菜单。房产模型延用原表名、12 个字段和示例的外部 ID，升级时沿用现有记录。

## ACL 表

CSV 第一行依次声明外部 ID、说明、模型、组，以及读、写、新建、删除。1 授予该项，0 代表这一行没有授予该项。用户从所有适用组获得的 ACL 会累加。

| CSV 行 | 角色与模型 | 权限 |
| --- | --- | --- |
| access_estate_property_user | 经纪人，房产档案 | 读、写、新建。沿用旧外部 ID，升级会更新原先授予全体内部用户的 ACL。 |
| access_estate_property_manager | 经理，房产档案 | 读、写、新建、删除，业务动作只允许删除草稿房产。 |
| access_estate_property_type_agent | 经纪人，房产类型 | 读。 |
| access_estate_property_type_manager | 经理，房产类型 | 读、写、新建、删除，被房产引用时外键阻止删除。 |
| access_estate_property_tag_agent | 经纪人，房产标签 | 读。 |
| access_estate_property_tag_manager | 经理，房产标签 | 读、写、新建、删除。 |
| access_estate_visit_agent / access_estate_visit_manager | 经纪人 / 经理，看房预约 | 四项均授权，业务代码只允许删除处于已预约状态的记录。 |
| access_estate_offer_agent / access_estate_offer_manager | 经纪人 / 经理，房产报价 | 四项均授权，业务代码只允许删除草稿报价。 |

[记录规则](security/estate_groups.xml) 把经纪人的房产、预约和报价限制到自己负责的范围。经理继承经纪人组，额外的组规则允许访问所有房产记录。视图中的角色决定按钮是否显示，服务器上的 Python 方法仍检查权限和状态。

## 跟一笔业务

1. 在 [房产菜单](views/estate_menus.xml) 找窗口动作，再到 [房产视图](views/estate_property_views.xml) 确认模型、视图与搜索条件。
2. 表单点「发布挂牌」会调用 [房产模型](models/estate_property.py) 的挂牌方法。预约数和报价数旁的智能按钮把房产 ID 加到明细筛选和新建默认值。
3. [看房预约](models/estate_visit.py) 在表单上用 onchange 预填结束时间，保存时由模型校验日期顺序。
4. 经纪人提交 [房产报价](models/estate_offer.py)，经理接受一笔。同一事务写入成交价、改变房产状态、关闭竞争报价。服务端用房产行锁协调审核，并通过 PostgreSQL 唯一索引限制同一套房产只能有一条已接受报价。

## 行内注释的读法

Python 语句、模型字段和 XML 声明旁的中文说明解释业务作用和执行时机。跨行 XML 标签的属性写在同一个标签内，注释放在整个标签前或标签闭合后。CSV 格式没有注释行，说明集中在本页的 ACL 表。XML 声明与结构性结束标签、空行及括号用来界定语法结构。

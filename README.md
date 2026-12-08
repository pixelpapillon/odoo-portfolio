# Odoo 开发作品集

**缺货分配决策 · 房产交易管理 · Owl 经纪工作台**

基于 **Odoo 18 Community** 的三个可安装模块。从 Python 业务规则、权限和数据一致性，到 Owl 交互、原生视图和端到端演示。

[缺货分配](#缺货分配工作台) · [房产管理](#房产管理) · [Owl 经纪工作台](#owl-经纪工作台) · [安装与演示](docs/run.md)

## 缺货分配工作台

**库存只够发 100 件，三张订单共要 160 件。** 计划员在同一张表里对比先下单先分和交期优先，查看每张订单的分配差额，提交一份有明确取舍的方案。

![缺货工作台显示 160 件需求、100 件可分配、60 件缺口，并排对比两套策略的逐单结果](screenshots/allocation-comparison.png)

| 订单 | 需求 | 先下单先分 | 交期优先 | 切换至交期优先 |
| --- | ---: | ---: | ---: | ---: |
| SO-A | 60 | 60 | 0 | −60 |
| SO-B | 60 | 40 | 60 | +20 |
| SO-C | 40 | 0 | 40 | +40 |
| **完整满足** | **3 单** | **1 单** | **2 单** | **+1 单** |

- **解释每一笔分配**。点开订单能看到策略排序、轮到该单时的可用量及欠货量。
- **把决策留在系统里**。计划员写明理由，主管批准。方案保留输入版本、逐单分配快照、申请人和审批人。
- **拦截过期审批**。库存或订单需求变动后，旧方案无法批准。同一批次只能批准一份方案。

[审批履历截图](screenshots/allocation-approval.png) · [逐单快照](screenshots/allocation-snapshot.png) · [移动端截图](screenshots/allocation-mobile.png) · [分配算法](addons/stock_allocation_workbench/models/allocation.py) · [审批与版本控制](addons/stock_allocation_workbench/models/allocation_batch.py) · [Owl 源码](addons/stock_allocation_workbench/static/src)

## 房产管理

**房源挂牌 → 预约带看 → 提交报价 → 主管接受 → 成交。** 经纪人在房源档案里追踪带看记录、最高有效报价和成交价。主管可以分派房源、确认成交并查看团队记录。

![海棠公寓房源状态为已成交，价格栏显示 700,000.00，页面下方保留已接受的报价](screenshots/estate-deal.png)

- 经纪人通过记录规则访问自己负责的房源、预约和报价。
- 服务器校验预约起止时间和报价状态，同一房源只允许一份已接受报价。
- 原生搜索、筛选、状态栏与智能按钮把业务记录连在一起。

[主管审核报价](screenshots/estate-offer.png) · [房产模型](addons/estate_practice/models) · [权限规则](addons/estate_practice/security/estate_groups.xml) · [业务测试](addons/estate_practice/tests)

## Owl 经纪工作台

**待带看、逾期待看和待确认报价集中在一屏。** 经纪人看个人待办，主管看团队队列。点指标就进入与该指标口径一致的原生记录列表，下方日程可直达预约表单。

![Owl 经纪工作台展示团队的三类待办和接下来的带看安排](screenshots/estate-owl.png)

- 基于 Owl 组件、QWeb 模板和 Odoo ORM、Action 服务构建。
- 统计与点击跳转复用同一组查询条件。刷新失败时保留已有数据，并提供键盘可达的重试按钮。
- 从房源表单可直达工作台，房源列表也提供 Owl 状态组件。

[Owl 组件与模板](addons/estate_desk/static/src) · [HOOT 测试](addons/estate_desk/static/tests/estate_desk.test.js)

## 运行项目

三个模块可以安装在同一个 Odoo 18 库中。经纪工作台依赖房产管理，缺货分配工作台可独立安装。 [启动命令、演示数据与回归测试](docs/run.md)

项目采用 [LGPL-3.0](LICENSE)。[GPL-3.0 原文](LICENSES/GPL-3.0.txt)

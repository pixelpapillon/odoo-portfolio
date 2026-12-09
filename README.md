# Odoo 18 · 交易与分配决策

三个可安装的 Odoo Community 模块。房产交易约束报价和成交的写入顺序，Owl 按当前岗位组织待办，缺货工作台在同一份库存上计算并解释分配方案。

[缺货分配](#缺货分配工作台) · [房产管理](#房产管理) · [Owl 经纪工作台](#owl-经纪工作台) · [安装与验证](docs/run.md) · [架构审查与机制实验](docs/architecture-review.md)

[English technical overview](README.en.md)

## 缺货分配工作台

**80 件库存，四张订单需求 160 件。** 两套顺序规则均完整满足 1 单；齐套最大化完整满足 2 单，而且保住最早到期的大单。要完整满足第 3 单，库存至少要有 **105 件**。

![缺货工作台并排展示 FIFO、交期优先和齐套最大化，以及提高齐套数的最低库存](screenshots/allocation-comparison.png)

| 订单 | 需求 | 先下单先分 | 交期优先 | 齐套最大化 |
| --- | ---: | ---: | ---: | ---: |
| SO-T-A | 55 | 55 | 55 | 55 |
| SO-T-B | 40 | 25 | 25 | 0 |
| SO-T-C | 40 | 0 | 0 | 0 |
| SO-T-D | 25 | 0 | 0 | 25 |
| **完整满足** | **4 单** | **1 单** | **1 单** | **2 单** |

- **解释为什么选这两单。** 算法先算可齐套单数上界，再按交期检查能否选入订单，同时保留达到上界的可能。订单详情还会算出：若必须保住这一单且维持当前齐套数，库存最低需要多少。
- **审批和重传可追溯。** 同版本同内容的重复提交复用原方案。两次审批竞争只能采用其中一份。历史快照保留当时的算法版本与逐单分配。
- **量化覆盖与耗时。** 4,008 个穷举组合与独立暴力求解结果一致。10,000 单混合需求场景中，三策略分别完整满足 3,342、3,334、5,756 单；本机三策略纯计算中位数约 41 ms。 [算法证明、反例与基准](docs/stock-analysis.md) · [Hypothesis 性质测试](tests/test_allocation_properties.py)

[库存变动实拍](screenshots/allocation-supply-scenario.png) · [单笔订单的齐套反事实](screenshots/allocation-counterfactual.png) · [审批履历](screenshots/allocation-approval.png) · [逐单快照](screenshots/allocation-snapshot.png) · [移动端](screenshots/allocation-mobile.png) · [算法实现](addons/stock_allocation_workbench/models/allocation.py)

## 房产管理

**房源挂牌 → 预约带看 → 报价送审 → 主管接受 → 成交。** 海棠公寓示例走到 **700,000.00** 成交，并保留买方和来源报价。

![海棠公寓已成交，表单显示成交价及已接受的报价](screenshots/estate-deal.png)

| Odoo 18 房产教程 | 本项目的改动与实测 |
| --- | --- |
| 练习房源、报价关系和接受、拒绝动作 | 加入独立带看记录和岗位范围，区分业主与成交买方。主管审核将来源报价、成交价与房源状态一起更新。 |
| 要求一套房只接受一笔报价 | 部分唯一索引约束已接受数量，父房产行版本协调子报价变化。两个真实数据库事务复现了旧版遗留草稿；修订后旧事务收到序列化冲突，重试后关闭竞争草稿。 |
| 用计算字段获取最高报价 | 最高有效报价与预约、报价数量用批量数据库聚合。150 套房、6,000 笔报价和 1,500 笔带看，输出一致，SQL **8 → 3**，后端计算中位数 **53.95 → 15.69 ms**，Python 跟踪的分配峰值 **5.53 → 0.13 MB**。 |

[Odoo 课上动作演示](https://www.odoo.com/slides/slide/actions-demo-5537) · [开发教程](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101.html) · [首发与修订对照、实验命令](docs/estate-analysis.md) · [主管审核报价界面](screenshots/estate-offer.png)

## Owl 经纪工作台

**待带看、进行中、逾期带看和待确认报价。** 经纪人看个人队列，主管看团队。点统计进入同一业务口径的原生列表，点日程直接打开预约。

![经纪工作台显示四个队列、查看范围和接下来的带看](screenshots/estate-owl.png)

| Odoo 18 Dashboard 教程 | 本项目的改动与实测 |
| --- | --- |
| 组件、统计请求、共享服务和图表 | 对接房产真实记录和岗位权限。服务端定义同一套 UTC 队列边界，统计、预览和钻取沿用相同条件；开始时归入进行中，结束时归入逾期。 |
| 客户端服务组织数据加载 | 首发版要一次角色请求，再并行发出四个数据请求。新版合并成 **1 次业务数据 RPC**，请求数 **−80%**，串行网络轮次 **2 → 1**。 |
| 通过组件展示状态 | 失败时保留上次数据并提供重试。用 30,000 笔带看和 12,000 笔报价做同口径测量，SQL **6 → 4**；经纪人 **12.21 → 8.62 ms**，主管 **10.74 → 7.21 ms**，均为服务器中位数。另用 10 万笔预约和 4 万笔报价复测，主管中位数 **17.69 → 9.90 ms**。 |

OWL 视频课用 CRM Leads 演示调用模型服务。这里把同一个服务用于岗位授权下的聚合快照和原生清单导航。浏览器共测 12 次刷新/角色，两版的本机完成时间都约 82 ms。 [视频课 ORM Service](https://www.odoo.com/slides/slide/orm-service-9331) · [Dashboard 教程](https://www.odoo.com/documentation/18.0/developer/tutorials/discover_js_framework/02_build_a_dashboard.html) · [指标口径与性能复现](docs/owl-analysis.md) · [Owl 源码](addons/estate_desk/static/src)

## 事务、证据与原生库存

- 房产的接受、成交和取消支持请求回执。成交关闭待带看，取消同时关闭待带看与待处理报价，历史继续可查。两事务竞争和异常旧库已纳入 CI。 [生命周期与迁移](docs/estate-lifecycle.md)
- 缺货方案保存规范化输入、策略、结果和 SHA-256 摘要，可用独立实现验算。库存试算显示哪些订单多分、少分或失去齐套。 [证书与增量试算](docs/stock-analysis.md)
- 可选原生库存模块从 Sales 交货导入需求。执行时通过 Odoo 原生移动拆分并预留，释放时核对实际移动行。 [安装与事务边界](docs/native-inventory.md)

## 运行与验证

[容器启动、演示账号和验证命令](docs/run.md) · [CI 安装、历史库升级、HOOT 与 Chrome](https://github.com/pixelpapillon/odoo-portfolio/actions) · [20 条机制路线及取舍](docs/architecture-review.md) · [浏览器延迟与内存](docs/performance.md)

项目采用 [LGPL-3.0](LICENSE)。[GPL-3.0 原文](LICENSES/GPL-3.0.txt)

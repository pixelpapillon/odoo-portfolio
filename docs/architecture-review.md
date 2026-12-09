# 架构审查与机制实验

应用层基线是首次发布提交 [`e02d13b`](https://github.com/pixelpapillon/odoo-portfolio/tree/e02d13b23d0d23d750f2b4449cc5dcbeaed0d62c)。房产和 Owl 的教程基线分别来自 Odoo 18 的 Server Framework 101 与 Dashboard 章节。性能实验用同一份合成负载比较仓库的两个版本，教程负责说明功能来源。 [房产教程](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101.html) · [Dashboard 教程](https://www.odoo.com/documentation/18.0/developer/tutorials/discover_js_framework/02_build_a_dashboard.html)

## 三个模块的决策边界

房产交易的写入单位是房源及其子记录。报价和房源更新需要在一个事务中满足业务约束。经纪工作台从业务表生成可导航的读快照，访问范围由 ORM 决定。缺货分配保留输入、策略和批准结果，每个批准结果对应一次可追溯决策。

共同点是让服务器定义范围与时间、用数据库约束或事务维护不变量，并为可能重传的指令保留明确语义。房产的竞争是同一房源的报价集合变化，库存批准的竞争是同一版本计划的选择，工作台关心的是读操作之间的一致性。三者共用 Odoo ORM、事务与测试设施，各自保留适合该业务的状态和约束。 [Odoo ORM](https://www.odoo.com/documentation/18.0/developer/reference/backend/orm.html) · [Odoo 18 事务重试实现](https://github.com/odoo/odoo/blob/18.0/odoo/service/model.py) · [PostgreSQL 事务隔离](https://www.postgresql.org/docs/18/transaction-iso.html)

此页保留首轮机制探索和量化基线。当前公司隔离、交易收尾和库存接入以新实现为准。 [房产事务与升级](estate-lifecycle.md) · [可选原生执行](native-inventory.md) · [浏览器数据](performance.md)

## 探索路线

| 机制 | 判断依据、已知收益与代价 |
| --- | --- |
| 1. 用父记录版本显式表达跨模型写冲突 | **实现。** 报价的有效写入更新父房源版本。仅行锁可以阻塞竞争者，但在 Repeatable Read 里等待结束不会自动刷新既有快照。新版冲突事务整轮重试。每次修改多一次父行更新，同房源高争用时可能增加重试。 [房产分析](estate-analysis.md) |
| 2. 交给数据库拒绝两笔已接受报价 | **保留。** 部分唯一索引和服务端生命周期校验分别约束计数与合法转换。索引约束“至多一笔”，房源来源和买家仍需关系及状态规则。 [PostgreSQL 部分索引](https://www.postgresql.org/docs/16/indexes-partial.html) |
| 3. 消去冗余交易含义 | **实现。** 买家从已接受报价的关系取得，业主保持独立；按状态判断能否成交。若未来接受后允许变更买方，需要明确更正流程或版本历史。 [房产分析](estate-analysis.md) |
| 4. 预约冲突建模为资源和半开区间 | **设计评估。** 对具备独占性的资源，范围排斥约束可让同一资源的两个重叠区间无法同时入库，首尾相接仍允许。经纪人、钥匙和开放看房是否独占由运营政策决定。一次对全部预约强制排斥会拒绝正常集体带看，历史冲突也必须先处理。 [PostgreSQL 范围类型与排斥约束](https://www.postgresql.org/docs/16/rangetypes.html#RANGETYPES-CONSTRAINT) · [OCA 资源预约](https://github.com/OCA/calendar/tree/18.0/resource_booking) |
| 5. 原生公司隔离与关系校验 | **实现。** 使用公司必填、全局公司规则和 `check_company` 限制读取和关系写入。升级优先使用旧负责人所属公司，无法推断时使用主公司。真实历史归属应在升级前核对。 [Odoo 多公司指南](https://www.odoo.com/documentation/18.0/developer/howtos/company.html) |
| 6. 事件溯源或选择性审计 | **决策。** 房产保留交易来源，缺货保留不可变审批证据。完整事件重放会要求历史命令语义、投影迁移与权限重放规则。引入外部异步执行时，事务外箱和可去重事件 ID 更合适。 [Debezium Outbox Event Router](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html) |
| 7. 用数据库分组聚合替代子表对象展开 | **实现并测量。** 报价、带看统计返回每房源结果，消除大量 ORM 对象物化。冷热缓存分开，限制结论在测量的数据和操作。 [房产基准](estate-analysis.md) · [Odoo 性能指南](https://www.odoo.com/documentation/18.0/developer/reference/backend/performance.html) |
| 8. 工作用一个服务器时间和事务快照 | **实现并测量。** 角色、统计和预览合为一次应用数据请求，秒级边界由服务器确定。钻取是一次新的授权查询，之后发生的预约与权限变化可以改变行数。 [Owl 分析](owl-analysis.md) |
| 9. 由同一规则生成统计和钻取域 | **实现。** 动态区分尚未开始、正在进行和已过结束时间。聚合建立在 ORM 授权结果之上，共用队列判断。依赖 Odoo 18 的查询接口，升级时要验证扩展兼容。 [Owl 分析](owl-analysis.md) |
| 10. 部分索引、选择率与访问模式 | **SQL 实验。** 相同条件下单人和团队收益差异显著。每条索引还增加写入、磁盘和维护成本，需根据真实角色分布、更新率和执行计划选择。 [查询探针](#postgresql-索引实验) |
| 11. 轮询、增量和跨用户缓存 | **架构评估。** 分段时间自然跨越开始、结束两个边界，单写事件不足以驱动更新。共享缓存若缺少用户、公司和权限维度，会污染数据范围。保留显式刷新和失败保留上次数据；如引入推送，消息仅提示失效，客户端重读授权快照。 [Odoo 服务与生命周期](https://www.odoo.com/documentation/18.0/developer/reference/frontend/services.html) |
| 12. 先看待办，再钻取原始记录 | **实现与浏览器验证。** 按钮允许通过键盘进入同口径原生清单，保留失败反馈和重试。此处验证的是操作路径与结果，尚无真人对照数据可量化节省时间。 [Owl 分析](owl-analysis.md) · [Shneiderman，信息浏览与按需详情](https://www.cs.umd.edu/~ben/papers/Shneiderman1996eyes.pdf) |
| 13. 先证明目标可达到，再决定优先顺序 | **实现。** 单商品整数库存下先求完整订单数上界，再在上界内按交期字典序择优。重复需求量、同日优先级和确定性排序纳入差分检验。 [缺货分配分析](stock-analysis.md) |
| 14. 对 FIFO 和交期优先自动找反例 | **执行实验。** 供应 1、早订单需求 2、晚订单需求 1 时，两套顺序都可能先给早单 1 件，完整单数为 0；可行最优为 1。该结果用穷举得到，证明顺序规则并不最大化完整订单数。 [反例探针](../scripts/probe_allocation_objectives.py) |
| 15. 给出可审计的库存敏感性 | **实现与小模型实验。** 最小需求前缀给出多完成一单的库存阈值。示例需求 4、2、2 时，供给从 4 提高到 7 仍最多完成 2 单，到 8 才能全部完成。全局阈值和某笔订单的履约条件含义不同。 [缺货分配分析](stock-analysis.md) · [反例探针](../scripts/probe_allocation_objectives.py) |
| 16. 利润、齐套、公平的多目标取舍 | **执行小规模 Pareto 枚举。** 库存 4，需求 4、2、2，完整交付贡献为 100、30、30，非支配点是完整 1 单贡献 100 和完整 2 单贡献 60。上线需明确哪些指标是硬门槛，并有数据定义。利润与任意量价关系可成为背包问题，多 SKU 齐套和固定客户配额也超出当前证明。 [Mavrotas 的 ε-约束法](https://doi.org/10.1016/j.amc.2009.03.037) · [Pisinger 的背包算法研究](https://doi.org/10.1287/opre.47.4.570) |
| 17. 供应不确定性与未来订单 | **设计评估。** 若目标是供给区间下的最坏完整单数，固定方案可先按可信下界核算。没有有效概率与服务约束时，单一期望值容易把尚未到货的库存视为可执行承诺。在线方案另需为未来需求明确保留配额和承诺时限。 |
| 18. 将决策与原生库存执行分开 | **实现并验证。** 可选执行 addon 连接批准计划和销售移动，逐行核对原生预留，失败整次回滚。已发货和更广的物流路径继续由原生仓库流程管理。 [下一节](#原生库存集成的接口契约) |
| 19. 幂等与恢复 | **实现及复核。** 提交重传复用满足条件的方案，重复批准不改写审批身份和时间；同时竞争两份方案只保留一个批准结果。前端传输不能确认写入时，刷新读取数据库再操作。需要跨进程副作用时为批准计划设唯一执行引用。 [缺货分配分析](stock-analysis.md) · [OCA Queue Job](https://github.com/OCA/queue/tree/18.0/queue_job) |
| 20. 可复现验证设施 | **实现。** 镜像摘要固定，独立数据库做干净安装和有历史记录的升级，浏览器跑真实动作及 HOOT。Python 性质测试与穷举小模型覆盖不同失败空间。 [验证脚本](../scripts/verify_container.sh) · [Actions 工作流](../.github/workflows/verify.yml) |

## 原生库存集成的接口契约

1. **读取。** 映射 `sale.order.line` 与待处理 `stock.move`，固定产品、公司、仓库、库位、所有者、批次和 UoM。可用量按 Odoo 使用的库存范围、预留和舍入规则计算。Purchase 和 Manufacturing 进入带时间的预计供给场景，已到库库存单独作为可执行数量。 [Odoo Sales 与库存模型](https://github.com/odoo/odoo/tree/18.0/addons/sale_stock/models) · [Odoo 数量与预留逻辑](https://github.com/odoo/odoo/blob/18.0/addons/stock/models/stock_quant.py)
2. **批准。** 写入计划与逐单审计，记录输入的来源版本和 UoM。批准表示内部授权，仓库中的数量变化仍通过库存事务处理。申请人可看到计划状态与执行状态分别处在哪一环。
3. **执行。** 在独立原生库存事务重新解析并校验移动与可用量，按稳定顺序交给 picking 或 move 的预留入口。Odoo 的 `action_assign` 会用自身优先级排序和预留，批量调用它不能假设逐数量复现规划结果。若要求精确限定每单预留量，需要验证原生拆分和补单能否保持销售链与已分配量。用户权限不足、已部分预留、批次/序列号不符、库存被其他事务取得都可使执行效果偏离计划。 [Odoo picking 的 `action_assign`](https://github.com/odoo/odoo/blob/18.0/addons/stock/models/stock_picking.py) · [OCA ATP Release](https://github.com/OCA/stock-logistics-reservation/tree/18.0/stock_available_to_promise_release)
4. **核对与补偿。** 对同一计划保留唯一执行引用，再读取原生已预留量和履行状态。补偿通过标准解预留、取消或退货流程记录结果，已完成的库存移动遵循库存与会计审计。ERPNext 的预约记录把凭证、预留和取消关联起来，可用于对照这一界线。 [ERPNext 库存预约实现](https://github.com/frappe/erpnext/blob/version-15/erpnext/stock/doctype/stock_reservation_entry/stock_reservation_entry.py)

在独立的 Odoo 18 容器里完成了一个原生验证。两个销售单各要 2 件，现有库存 3 件。通过原生预留得到 2 + 1，第二单重复请求仍是 2 + 1，解除第一单预留再尝试得 0 + 2。物理库存一直为 3；销售行与库存移动保持关联；原生 UoM 换算一打为 12 件。PO/MRP 在该验证库中安装，预计供给映射仍属独立场景，当前执行桥使用原生现存可用量。 [原生验证脚本](../scripts/probe_odoo_reservation.py) · [容器 CI 结果](https://github.com/pixelpapillon/odoo-portfolio/actions/runs/48232517080)

工作台批准生成内部分配计划，另一步通过可选模块执行原生预留。后续扩展到已部分交付、序列号和多步配送时，需要为这些物流路径定义相应约束和补偿。 [当前执行合同](native-inventory.md)

## PostgreSQL 索引实验

在 PostgreSQL 18.3 的临时表创建 200,000 条预约，其中五分之一为已排期，100 位经纪人均匀分布。执行条件聚合，比较创建 `(agent_id, start_at, end_at) WHERE state = 'scheduled'` 前后。每种模式先热身，再取 7 次 `EXPLAIN ANALYZE` 的中位执行时间。两组的统计结果完全相同。 [可运行探针](../scripts/probe_queue_index.py)

| 范围 | 索引前 | 索引后 | 本地块访问中位数 |
| --- | ---: | ---: | ---: |
| 单经纪 400 条已排期预约 | 6.211 ms | 0.070 ms | 1,536 → 404 |
| 团队 40,000 条已排期预约 | 8.469 ms | 4.537 ms | 1,536 → 1,715 |

实验量化的是隔离条件下的查询机制。团队方案耗时降低但访问块增加。计时包含本机 PostgreSQL 的内存和执行计划行为；结果不含 Odoo 权限域、HTTP 和浏览器，也未测写入放大。这与真实工作台的端到端证据分开使用。

```bash
python3 scripts/probe_allocation_objectives.py
PGHOST=/path/to/socket PGPORT=5432 PGUSER=odoo PGDATABASE=postgres \
  python3 scripts/probe_queue_index.py
```

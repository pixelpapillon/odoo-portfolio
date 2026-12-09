# 房产管理的设计核对与实测

本页比较三份东西：Odoo 18 官方示例提出的业务要求、仓库首发提交 `e02d13b`，以及这一轮对 `estate_practice` 的修订。在 Odoo 18 Community、PostgreSQL 18 和 Python 3.12 环境里，修订后的新装和旧库升级均通过 6 项 Odoo 事务测试。两事务实测发现并修正了并发时遗留草稿报价的问题。聚合基准以相同输入验证输出一致，耗时中位数从 53.95 ms 降到 15.69 ms。 [后端模型](../addons/estate_practice/models/estate_property.py) · [报价模型](../addons/estate_practice/models/estate_offer.py) · [回归用例](../addons/estate_practice/tests/test_estate_practice.py)

新版的跨模型收尾、公司隔离及请求回执另见当前实现。下文的性能数据来自此前的统计重构。 [新版交易生命周期](estate-lifecycle.md)

## 官方教程、首发实现和这一轮的区别

| 关注点 | Odoo 18 官方房产练习 | 首发 `e02d13b` | 当前修订 |
| --- | --- | --- | --- |
| 数据关系 | 房产关联类型、标签、联系人及报价。一条报价只关联一套房产 | 房产关联业主、负责人、类型和标签；预约、报价各有独立模型与原生列表 | 买方通过成交报价关联显示，业主字段继续表示原业主 |
| 计算 | 练习从所有报价取最高价，从室内和花园算总面积 | 最高价只取已提交和已接受报价，面积可反算，智能按钮数预约和报价 | 保留计算口径。持久化房产通过 ORM 指示数据库做 MAX/COUNT，表单暂存记录通过内存关联计算 |
| 受理和成交 | 练习接受或拒绝、设置买方和成交价，并要求每套房产最多一笔已接受报价 | 经纪人提交、经理审核，数据库有部分唯一索引，接受后关闭当时读取到的竞争报价 | 报价增删改与审核共享房产行锁和行版本。旧快照触发完整事务重试后，能看到并关闭交易期间新建的草稿 |
| 报价业务口径 | 继承章节的练习要求创建报价时推进到收到报价，且后续报价不得低于已有报价 | 可以为挂牌房产新建任意正价草稿；提交后才进入有效报价，经理可选择较低但可接受的条件 | 保留既定工作流，增加有限价格验证；系统部分唯一性负责防止双重成交 |
| 权限 | 权限扩展练习已覆盖经纪组、经理组和记录限制 | 角色限制覆盖房产、报价和预约，同时检查对象归属与状态 | 聚合计数仍由 ORM 先应用当前权限；单组织练习仍须明确公司隔离后才能扩成多公司 |
| 预约 | 房产基本教程没有独立预约排班的要求 | 预约独立管理，必须结束晚于开始，记录负责人和完成、取消状态 | 保留现有预约口径，下面说明排班冲突与取消联动的独立业务选择 |

官方对照来自关系建模、计算、动作、约束、继承五章及权限扩展。正式代码还可考虑官方练习中的最低售出比例、按版本和币种比较金额精度，以及类型和标签命名唯一性。这些是不同的业务判断。 [关系](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101/07_relations.html) · [计算](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101/08_compute_onchange.html) · [动作](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101/09_actions.html) · [约束](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101/10_constraints.html) · [继承](https://www.odoo.com/documentation/18.0/developer/tutorials/server_framework_101/12_inheritance.html) · [权限扩展](https://www.odoo.com/documentation/18.0/developer/tutorials/restrict_data_access.html)

视频课《Actions demo》沿报价关系检验状态，再执行报价动作；《Constraints technicalities》区分简单 SQL 约束与 Python 校验。这个仓库把多会话下仍须成立的单份已接受报价和竞争草稿关闭条件分别交给唯一索引与父版本写入。 [Actions demo](https://www.odoo.com/slides/slide/actions-demo-5537) · [Constraints technicalities](https://www.odoo.com/slides/slide/constraints-technicalities-5668)

## 一条新草稿为什么会逃过原来的行锁

Odoo 在本机实例上使用 PostgreSQL **Repeatable Read**。事务第一次读取后，后续查询沿用同一数据快照。锁确保操作依次进入临界区。若先完成的事务只锁住房产行并插入报价，房产行没有真正更新，随后拿到锁的旧审核事务仍可能看不见这条草稿。数据库的部分唯一索引保障最多一笔 `accepted`，对漏关的草稿没有约束。 [PostgreSQL 事务隔离](https://www.postgresql.org/docs/18/transaction-iso.html#XACT-REPEATABLE-READ) · [部分索引](https://www.postgresql.org/docs/18/indexes-partial.html)

修订后，录入、编辑、删除、提交与拒绝报价都在持有同一房产行锁时递增内部 `offer_revision`。事务回滚时，修订也随之回滚。接受报价先复核权限与阶段，再用 ORM domain 找同一房产的草稿与待审候选，一起写入选中报价、竞争报价、房产状态和成交价。验收脚本使用两个真实数据库游标，审核方先读房产、录入方再插入草稿并提交，最后让审核方继续。

| Odoo Shell 两事务结果 | 首发 `e02d13b` | 修订后 |
| --- | --- | --- |
| 审核方第一次尝试 | 直接提交 | PostgreSQL 返回序列化冲突 `40001` |
| 整个事务重试后竞争报价 | 旧版无需重试，遗留 `draft` | `rejected` |
| 成交结果 | 原选中报价、510000、唯一一笔 `accepted` | 同左 |

脚本从新的事务显式重试一次。Odoo 的 Web 请求会在所支持的序列化失败路径中重试事务。独立于该测试，Odoo 回归通过另一个数据库保存点验证部分唯一索引拒绝第二笔 `accepted`，异常回滚后原成交价及竞价状态保持。额外父行更新增加每次报价变更的一次写入和同房产竞争时的重试开销。 [复现脚本](../scripts/bench_estate.py) · [测试源码](../addons/estate_practice/tests/test_estate_practice.py) · [Odoo 18 服务端重试](https://github.com/odoo/odoo/blob/18.0/odoo/service/model.py)

## 批量聚合的可复现基准

一次计算 **150 套房产、6,000 条报价、1,500 条预约** 的预约数、报价数和最高有效报价。以同一个 Shell 脚本分别加载两个版本的实际方法，种子时间排除，先预热一轮，再测 9 次。每轮清空 ORM 缓存，继续使用预热过的本机数据库；Python 内存另测一轮，以 `tracemalloc` 给出的峰值作为进程内 Python 分配指标。两版结果的 SHA-256 都是 `80ea5cdff3a8297af99d8c9d79d94867f3f948b8ad72f97abdf01b6f29be3a99`。

| 指标 | 首发 `e02d13b` | 修订后 | 本次改变量 |
| --- | ---: | ---: | ---: |
| 单次计算耗时中位数 | 53.95 ms | 15.69 ms | −70.9% |
| Odoo 游标 SQL 请求 / 次 | 8 | 3 | −62.5% |
| Python 跟踪峰值 | 5,527,329 B | 133,801 B | −97.6% |

三个 SQL 聚合分别计算预约数、报价数和最高有效报价。首发代码经过 recordset prefetch，但仍须把明细转成 Python 记录集后处理。聚合把明细过滤和运算留给数据库，每个组只返回一行。这是对指定规模的后端计算测量，页面加载耗时、数据库服务器内存和互联网流量要用相应方法分别测量。 [测量脚本](../scripts/bench_estate.py) · [Odoo 批处理指南](https://www.odoo.com/documentation/18.0/developer/reference/backend/performance.html)

## 升级、历史记录和验证命令

版本由 `18.0.1.0.0` 升到 `18.0.1.1.0`。新增内部修订号，买方沿既有成交报价读取。升级脚本只把已接受或已成交房产的草稿、待审竞价改为拒绝，前提是有效的已接受报价属于同套房产，且金额与成交价一致。没有足够依据的旧单留待人工核实。测试升级实际修复一笔 **590000** 的遗留草稿，原赢家、510000 成交价和最高有效报价保留。旧 `noupdate` 样例更名及 910000 期望价格、字典手动排序也保留。相同六项回归在空库及升级库分别通过。 [升级脚本](../addons/estate_practice/upgrades/18.0.1.1.0/post-close-competing-offers.py) · [Odoo 版本升级脚本指南](https://www.odoo.com/documentation/18.0/developer/reference/upgrades/upgrade_scripts.html)

准备独立 Odoo 18 环境，配置同一 PostgreSQL 用户并创建两个以 `odoo_estate_audit_` 开头的验证库。在公开仓库根目录运行下例。公开仓库之外的 Odoo 路径由环境变量提供。并发脚本会在验证库写入一套合成房产，适合用一次性库。使用精简 Odoo 源码时，可沿用本地仅加载项目测试的 CLI 包装；完整 Odoo 使用标准入口。

```bash
# 用一个已有目录存放公开版比较工作树，准备两个独立数据库。
baseline_root="$(mktemp -d)/baseline"
git worktree add --detach "$baseline_root" e02d13b
createdb odoo_estate_audit_old
createdb odoo_estate_audit_current

# ODOO_SRC 是 Community 18.0 源码根，ODOO_PY 是其已配置的 Python。
current_addons="$ODOO_SRC/addons,$PWD/addons"
old_addons="$ODOO_SRC/addons,$baseline_root/addons"
"$ODOO_PY" "$ODOO_SRC/odoo-bin" --addons-path "$old_addons" \
  -d odoo_estate_audit_old --without-demo=all -i estate_practice --no-http --stop-after-init
"$ODOO_PY" "$ODOO_SRC/odoo-bin" --addons-path "$current_addons" \
  -d odoo_estate_audit_current --without-demo=all -i estate_practice \
  --test-tags /estate_practice --no-http --stop-after-init

# 依次用两个版本运行统计和双游标验证，避免互相影响测量。
for mode in stats concurrency; do
  ESTATE_AUDIT_MODE="$mode" "$ODOO_PY" "$ODOO_SRC/odoo-bin" shell \
    --addons-path "$old_addons" -d odoo_estate_audit_old --no-http < scripts/bench_estate.py
  ESTATE_AUDIT_MODE="$mode" "$ODOO_PY" "$ODOO_SRC/odoo-bin" shell \
    --addons-path "$current_addons" -d odoo_estate_audit_current --no-http < scripts/bench_estate.py
done

# 最后才升级旧库，核对日志里的迁移数量和事务测试结果。
"$ODOO_PY" "$ODOO_SRC/odoo-bin" --addons-path "$current_addons" \
  -d odoo_estate_audit_old -u estate_practice --test-tags /estate_practice --no-http --stop-after-init
```

## 多公司和预约边界

- **多公司。** 本模块按负责人划范围。经理全量规则覆盖这个试验数据库。如果运行环境要在同库隔离业务公司，需先定房源归属和可共享联系人，再给房源、预约和报价加明确的 `company_id` 并核对旧档案归属。子模型可从房源继承公司，关系字段用 `check_company=True` 与 `_check_company_auto` 验证，三类业务模型都应用基于已启用 `company_ids` 的全局规则。公司规则与岗位规则取交集，避免经理组的全量规则放大公司范围。测试应包含同一个人在 A 与 B 公司切换、跨公司关系被拒绝以及共享联系人策略。 [Odoo 多公司开发指南](https://www.odoo.com/documentation/18.0/developer/howtos/company.html)
- **预约冲突。** 当前预约校验开始、结束顺序，支持提前标记完成，取消房产会保留现有预约和报价。下一步取决于实际资源口径。独占经纪人看房按人拦截重叠，代理协作可能允许同房多人预约，开放参观可能按房或时段核算多个名额。若明确独占，先引入可持久标识的被占用资源与半开区间 `[开始, 结束)`，梳理取消、改派、跨时区与已有重叠数据，再考虑 PostgreSQL GiST 排除约束。应用层简单的「先查重叠再插入」在并发时可能失效。 [PostgreSQL 范围与排除约束](https://www.postgresql.org/docs/18/rangetypes.html#RANGETYPES-CONSTRAINT)
- **钱和审计。** 目前使用单币种 Float，有限价格检查覆盖正常 ORM 新建、改价和历史报价接受。原已有的异常数据不会被静默重写。正式采用多公司币种时，应让公司与币种成为显式关系，讲清量化单位、汇率时间点和舍入，再设计迁移。报价可以追到成交记录；如要求可稽核的审批人、时刻、原因及拒绝理由，应新增专门的审计模型或应用消息追踪。

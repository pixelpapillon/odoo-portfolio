# 经纪工作台的数据、权限与性能复盘

工作台每次刷新从 **5 次浏览器模型调用降到 1 次**。同一角色、同一 UTC 时点、按相同业务口径比较，30,000 条预约和 12,000 条报价下，单轮数据访问从 **6 条 SQL 降到 4 条**。预约状态也更精确，预约时间窗内显示为「带看进行中」，从结束时刻起，仍未处理的预约才属于逾期。

## 按代码入口审查

| 入口 | 既有实现 | 本次改动与核对 |
| --- | --- | --- |
| 后台菜单、房产智能按钮 | 通过客户端动作 tag 打开同一个 Owl 页面。表单入口在服务端另查房产读权限和经纪组。 | 保持两条入口及其动作 ID，统一复用组检查。房产列表的状态标签、XPath 和原生导航继续交由既有扩展。 |
| Owl 刷新 | 先查主管组。拿到客户端时间后并发查询三张卡以及预约预览。界面按一份对象更新，但底层 RPC 各有事务。 | `get_estate_desk_snapshot()` 在服务端先校验角色，再从一次请求的 ORM 环境读取全部数据。浏览器透传限定条件、格式化时间、更新界面。 |
| 卡片筛选 | 「待带看」和「逾期」按开始时间二分。处于预约时间窗的记录也会进入逾期。 | 正常开始、结束的预约时段分成三类，数据库计数与列表筛选共用同一张区间定义。完成和取消的预约不在三个预约队列内。 |
| 关闭前端、请求延迟或断线 | 刷新期间保留旧卡片，失败可重试。 | 保留响应式状态、重复请求保护与失败后的重试焦点。服务由 `useService` 获取，Odoo 在组件销毁后保护异步服务调用的延续。测试包含延迟中禁止重发、失败保留旧卡片、重试切换到新的结果。 |
| 原生清单 | 点击传递本轮域，Odoo 根据模型和访问权限打开清单。 | 仍直接传递服务端域。「统计时点」和「当前清单」说明两者的关系。时间条件固定，点击时读取当前数据和权限。 |

[模型代码](../addons/estate_desk/models/estate_property.py) · [客户端动作与 XPath](../addons/estate_desk/views/estate_desk_views.xml) · [Owl 刷新与跳转](../addons/estate_desk/static/src/estate_desk.js)

## 时间边界与授权

`T` 是服务器 `fields.Datetime.now()` 取得的 UTC 秒。服务器与浏览器都使用同一 `captured_at`。浏览器按用户时区显示，不用本机时间重新判断归属。

| 队列 | 限定条件 |
| --- | --- |
| 待带看 | `scheduled` 且 `start_at > T` |
| 带看进行中 | `scheduled` 且 `start_at <= T < end_at` |
| 逾期带看 | `scheduled` 且 `end_at <= T` |
| 待确认报价 | `submitted` |

在 `09:00` 查到一条 `09:00–10:00` 的预约，它属于「进行中」。到 `10:00` 仍是已预约时，它属于「逾期」。业务模型要求 `end_at > start_at`。在这个前提下，每条已预约记录归入三个预约队列中的一个。这里的「进行中」表示它在预约时窗内，业务人员还可以登记实际完成或取消。 [预约模型约束](../addons/estate_practice/models/estate_visit.py)

公开 RPC 的参数中没有调用人、分组、模型名、客户端时间或查询域。经纪组通过服务器检查后，经纪人只查询自己负责的记录，经理沿用自身记录权限。预约计数先用 Odoo 18 的 `_search()` 取得经过模型 ACL 和记录规则的 Query，再检查 `start_at`、`end_at` 的字段访问，界定在这批已授权记录上计算三个 SQL `COUNT(*) FILTER`。列名和操作符固定，时间作为绑定值。`SQL.identifier(..., to_flush=...)` 和 `env.execute_query()` 让 Odoo 在执行前刷新查询依赖。报价计数和最多六条预览使用常规 ORM。PostgreSQL 不把预约全量返回给 Python 或浏览器。 [服务端实现](../addons/estate_desk/models/estate_property.py) · [Odoo 18 ORM](https://www.odoo.com/documentation/18.0/developer/reference/backend/orm.html) · [Odoo 18 访问规则](https://www.odoo.com/documentation/18.0/developer/reference/backend/security.html)

本机 Odoo 18 使用 PostgreSQL `REPEATABLE READ`。一轮请求里，计数和预览的数据库读取属于同一事务。清单点击是下一次请求。如果另一位用户已经确认报价、完成预约或改派房产，新的清单会按新数据和当前账号的权限展示。返回卡片的域只固定统计使用的条件与时点。测试特意在改派后检查原经纪人无法再用旧域读记录。 [角色与对照测试](../addons/estate_desk/tests/test_snapshot.py)

## 对照官方 Owl 教程

官方看板教程从客户端动作开始，通过服务获得服务器统计，再演示跨页面缓存和定期更新。本项目使用相同的动作注册与原生窗口导航。工作台的数据对角色敏感，时间边界会自然移动，因此每次打开或主动刷新都重新取数。统计端借用了官方性能指导的批量思路。这里要比较两个时间字段形成的三个区间，条件聚合比按全部预约时间字段分组更贴合这份输出。`_search` 是 Odoo 内部 API，升级主版本时应重跑权限、边界和同域计数测试。 [Odoo 18 看板教程](https://www.odoo.com/documentation/18.0/developer/tutorials/discover_js_framework/02_build_a_dashboard.html) · [Odoo 18 性能与批量操作](https://www.odoo.com/documentation/18.0/developer/reference/backend/performance.html)

## 基准实测

**等义数据层比较。** macOS 本机 Odoo 18 Community 和 PostgreSQL 18。独立数据库用两位经纪人负责的 40 套房源建立 30,000 条预约和 12,000 条报价，预约混合未开始、时窗内、逾期和已完成。冻结 UTC 时点，两种实现都产生四张卡和相同的预览。每种实现、每个角色热身 5 轮，交替测 30 轮。单轮先清 ORM 记录缓存，数据库保持热缓存。断言两种实现的总数和预览的前六条 ID 相同。`env.cr.sql_log_count` 记录 SQL 次数，耗时包含数据访问和返回对象构建。

| 角色 | 分开查询中位数 / P95 | 聚合快照中位数 / P95 | SQL |
| --- | ---: | ---: | ---: |
| 经纪 A | 12.21 / 18.58 ms | 8.62 / 12.27 ms | 6 → 4 |
| 房产主管 | 10.74 / 14.94 ms | 7.21 / 8.09 ms | 6 → 4 |

以上基准用四队列业务口径复现独立查询，便于比较计算方式。实际旧提交 `e02d13b` 的浏览器只有三张卡。本地 Chrome 对两个独立库分别预热 3 次、测量 12 次。旧版每刷新发 5 次页面模型调用，新版发 1 次。通过 Playwright 从点击到重新可操作的中位数都约为 82 ms，未观察到明确的页面耗时差异。时延会受数据库分布、索引、权限规则、网络和并发负载影响。新版浏览器用键盘进入「进行中」后，A 的表格共计 3,000 条、主管 6,000 条，与卡片一致。断开一次请求后，两种角色均保留原有数据，并可通过获得焦点的「重试」恢复。 [可复现基准](../scripts/bench_owl.py)

**扩展数据规模。** 换一个库，以相同布置和 30 轮方法生成 100,000 笔预约、40,000 笔报价。预览和统计仍逐轮一致。经纪人中位数 17.93 → 12.35 ms（P95 19.14 → 13.29 ms）；主管 17.69 → 9.90 ms（P95 18.56 → 10.48 ms）。每轮 SQL 均为 6 → 4。数据由正常业务 ORM 创建，两位经纪角色各负责一半房源，不能代替并发生产负载。

### 复测命令

用 Odoo 18 的源码命令进入。`ODOO_CONFIG` 按本机 PostgreSQL 配置设置，先用 PostgreSQL 管理员创建一个归 Odoo 数据库账号所有的专用库（名称以 `odoo_owl_` 开头）。脚本默认填充固定场景，保留种子时点以便复跑。

```bash
export REPO="$(pwd)"
export ODOO_ROOT=/path/to/odoo-18
export ODOO_CONFIG=/path/to/odoo.conf
export ODOO_OWL_DB=odoo_owl_benchmark
export ADDONS="$ODOO_ROOT/addons,$REPO/addons"

"$ODOO_ROOT/odoo-bin" -c "$ODOO_CONFIG" -d "$ODOO_OWL_DB" --addons-path="$ADDONS" \
  --without-demo=all -i estate_desk --stop-after-init
"$ODOO_ROOT/odoo-bin" shell -c "$ODOO_CONFIG" -d "$ODOO_OWL_DB" --addons-path="$ADDONS" \
  --no-http < "$REPO/scripts/bench_owl.py"

# 在另一个新装的基准库复测 10 万预约的规模。
# 将 ODOO_OWL_DB 改为该库，然后在 shell 命令前设置：
# ODOO_OWL_BENCH_VISITS=100000 ODOO_OWL_BENCH_OFFERS=40000

"$ODOO_ROOT/odoo-bin" -c "$ODOO_CONFIG" -d "$ODOO_OWL_DB" --addons-path="$ADDONS" \
  -u estate_desk --test-tags /estate_desk --stop-after-init
```

Owl 用例可在登录后打开 `/web/tests?headless&loglevel=2&preset=desktop&filter=%40estate_desk`。比较真实刷新时，在浏览器 Network 清空请求，连续点击一次刷新并观察模型接口，从 `has_group`、`search_count`、`search_read` 五次模型调用变为一次 `get_estate_desk_snapshot`。运行原版时使用 `e02d13b` 的独立源码与数据库。 [Python 测试](../addons/estate_desk/tests/test_snapshot.py) · [Owl HOOT 用例](../addons/estate_desk/static/tests/estate_desk.test.js)

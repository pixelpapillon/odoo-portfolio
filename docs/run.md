# 安装与演示

## 安装三套应用

准备 Odoo 18 Community 源码、该版本所需的 Python 依赖和 PostgreSQL。以下命令使用 Odoo 源码启动方式，在同一终端执行。将两个目录变量改为你机器上的路径。若 PostgreSQL 使用单独的用户、端口或密码，可在 `ODOO_CONFIG` 指定的 Odoo 配置文件中设置 `db_host`、`db_port`、`db_user` 和 `db_password`。由 PostgreSQL 管理员先创建 `odoo_portfolio`，并把数据库所有者设为 Odoo 的连接用户。

```bash
git clone https://github.com/pixelpapillon/odoo-portfolio.git
PORTFOLIO_DIR="$(cd odoo-portfolio && pwd)"
ODOO_DIR="/path/to/odoo-18"
ODOO_CONFIG="/path/to/odoo.conf"
ADDONS="$ODOO_DIR/addons,$PORTFOLIO_DIR/addons"
cd "$ODOO_DIR"

./odoo-bin -c "$ODOO_CONFIG" -d odoo_portfolio --addons-path="$ADDONS" \
  --without-demo=all --stop-after-init \
  -i estate_practice,estate_desk,stock_allocation_workbench
```

`-d` 指定要操作的数据库，`--addons-path` 把官方模块和作品集模块一起加入搜索位置，`-i` 接收逗号分隔的模块技术名。只体验缺货分配时可以将 `-i` 的值改为 `stock_allocation_workbench`，随后用管理员分配业务组并从原生表单建立批次。 [Odoo 18 CLI](https://www.odoo.com/documentation/18.0/developer/reference/cli.html)

## 载入演示并登录

三个模块安装后，设置一个唯一演示口令，再初始化数据。脚本创建示例用户、房源、预约、报价与分配批次。重复运行会保留已创建的记录。可以用系统的密码管理器生成并保存口令。

```bash
printf 'Demo password (12+ characters): '
read -rs ODOO_PORTFOLIO_DEMO_PASSWORD
printf '\n'
export ODOO_PORTFOLIO_DEMO_PASSWORD
./odoo-bin shell -c "$ODOO_CONFIG" -d odoo_portfolio --addons-path="$ADDONS" \
  --no-http < "$PORTFOLIO_DIR/scripts/seed_demo.py"
unset ODOO_PORTFOLIO_DEMO_PASSWORD

./odoo-bin -c "$ODOO_CONFIG" -d odoo_portfolio --addons-path="$ADDONS" \
  --http-interface=127.0.0.1 --http-port=8069 --no-database-list
```

用上一步设置的口令登录。 [打开本机演示](http://127.0.0.1:8069/web/login?db=odoo_portfolio)

| 体验 | 账号 |
| --- | --- |
| 经纪人的房源、带看和报价 | `estate.agent.a` |
| 团队工作台、报价确认和成交 | `estate.manager` |
| 华东仓试算与提交 | `allocation.demo.planner` |
| 查看所有演示批次和批准方案 | `allocation.demo.manager` |
| 华南仓的独立数据范围 | `allocation.demo.peer` |

1. 用房产主管打开 **房产管理 → 工作台**，点击待确认报价，打开「海棠公寓 A」的报价并接受。回到房源档案确认成交，查看价格回填和状态变化。
2. 用计划员打开 **缺货分配** 的华东仓批次，切换两套排序，对比 SO-C 的分配数量。选择交期优先，填写原因并申请审批。
3. 用主管批准这份方案，点 **查看快照**，核对逐单分配、算法版本、申请和审批信息。每批次对应一个仓库和 SKU，批准生成可追溯的分配计划。

## 回归测试

先创建归 Odoo 连接用户所有的独立测试数据库 `odoo_portfolio_test`，再运行以下命令。

```bash
./odoo-bin -c "$ODOO_CONFIG" -d odoo_portfolio_test --addons-path="$ADDONS" \
  --without-demo=all -i estate_practice,estate_desk,stock_allocation_workbench \
  --test-tags /estate_practice,/stock_allocation_workbench --stop-after-init
```

`--test-tags` 选中指定 addon 的 Python 测试。房产覆盖角色隔离、带看与报价成交，缺货分配覆盖排序边界、零库存、版本过期、审批权限与快照一致性。以管理员登录后，可在已安装界面的 `/web/tests?headless&loglevel=2&preset=desktop&id=9d0c036c` 入口运行 Owl 测试。 [房产测试](../addons/estate_practice/tests) · [缺货分配测试](../addons/stock_allocation_workbench/tests) · [Owl 测试](../addons/estate_desk/static/tests/estate_desk.test.js)

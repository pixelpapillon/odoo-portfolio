# 原生库存执行

`stock_allocation_native` 是可选的 Odoo 18 addon。它把已批准的分配接到真实的销售交货移动上。主工作台仍可以只用手工供给独立安装。

## 安装与操作

在安装三个主模块后的 Compose 演示库里执行。

```bash
docker compose stop odoo
docker compose run --rm -T --no-deps odoo --no-http --stop-after-init \
  -d odoo_portfolio -i stock_allocation_native
docker compose up -d odoo
```

1. 给操作员分配缺货审批和 Inventory 权限，并在 Sales 里授权其读取对应销售单。把要试验的配送操作类型设置为手动预留，使用单步发货仓库和无批次、无序列号的可库存产品。
2. 建立该仓库的销售单，确认后保留处于待预留状态的原生交货。库存可以由正常入库或盘点产生。
3. 在 **Shortage Allocation → Import Sales Deliveries** 选择仓库和产品。系统以销售交货移动生成需求，以同一来源库位的原生未预留量作为供给。订单数量换算成商品基础 UoM 的整单位。
4. 在 Owl 工作台试算并提交，批准后从 **Plan History** 打开方案，选择 **Reserve in Inventory**，再看按移动的执行记录。核对 Sales 关联、预留量和保留的剩余需求。
5. 要撤销尚未拣货的预留，在执行记录点 **Release Reservations**。库存重新可用；若此前拆分了移动，原销售交货仍保留两条需求。已拣货、已修改或已发货的移动交由原生仓库流程处理。

## 事务与权限

| 时点 | 发生的操作 |
| --- | --- |
| 导入 | 在当前用户公司和读取权限下选取符合条件的销售移动。一批最多 500 条。手工批次保持独立。 |
| 提交 | 锁批次，重新读取原生输入，冻结仓库、产品、来源库位、UoM、销售移动和需求。供给或移动发生变化时，要求重新导入。 |
| 批准 | 留存经过审批的决策。批准与物理预留是两个业务动作。 |
| 执行 | 锁审批批次及关联移动，验算快照，检查移动原样及现有供给，以 Odoo 原生拆分、确认和预留完成逐行操作。若任意一行实际预留不符，事务保存点回滚本次全部拆分和预留。 |
| 重放与撤销 | 每个批准方案有一条唯一执行记录。重发返回已有记录。释放需要当前操作权限和可核对的原生移动行，写入释放人和时间。 |

非整单位、批次序列号、整包、MTO、上游或下游链路与多步配送需要对应的调度合同。原生预留依赖所在 Odoo 版本的库存移动接口。释放保持销售数量，但不会自动合并已经拆分的移动。Purchase 和 Manufacturing 的预计到货可作为未来情景，当前执行以库存模型的现存可用量为准。 [Odoo 库存移动实现](https://github.com/odoo/odoo/blob/18.0/addons/stock/models/stock_move.py) · [业务实现](../addons/stock_allocation_native/models/execution.py) · [容器测试](../addons/stock_allocation_native/tests/test_native_execution.py)

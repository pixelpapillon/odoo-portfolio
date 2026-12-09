# 缺货分配工作台

把同一个仓库和 SKU 的供给与需求放到一张表里，比较先下单先分、交期优先与齐套最大化。面向计划员的 Owl 界面显示每单的排位、数量变化和缺口，主管可以批准方案并回查当时的逐单快照。

| 入口 | 实现 |
| --- | --- |
| 试算 | [纯 Python 分配算法](models/allocation.py) |
| 批次与审批 | [Odoo ORM、输入修订与行锁](models/allocation_batch.py) |
| 方案履历 | [冻结快照](models/allocation_plan.py)与[独立验算](models/proof.py) |
| 库存试算 | [需求队列复用与逐单变化](models/allocation_batch.py) |
| 交互界面 | [Owl、QWeb 和 SCSS](static/src) |
| 回归测试 | [分配、权限与审批](tests/test_allocation_workbench.py) |

[算法证明、反事实与基准](../../docs/stock-analysis.md) · [对比界面](../../screenshots/allocation-comparison.png) · [审批履历](../../screenshots/allocation-approval.png) · [逐单快照](../../screenshots/allocation-snapshot.png) · [安装与演示](../../docs/run.md)

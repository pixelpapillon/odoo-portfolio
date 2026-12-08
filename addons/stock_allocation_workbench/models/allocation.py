"""只用输入数据计算分配，便于将两套方案放在相同的库存快照上比较。"""

STRATEGIES = ("fifo", "due")  # 使用固定技术值保留历史可复算语义。
ALGORITHM_VERSION = "1"  # 以后修改优先级或缺货规则时产生新版本。


def compare_allocation(demands, available_qty):
    """返回逐单结果和两个策略的汇总，保持传入的数据不变。"""
    queues = {
        "fifo": sorted(demands, key=lambda row: (row["ordered_at"], row["id"])),
        "due": sorted(
            demands,
            key=lambda row: (row["promised_date"], -row["priority"], row["ordered_at"], row["id"]),
        ),
    }
    allocations = {}
    for strategy, queue in queues.items():
        remaining = available_qty  # 两次模拟独立使用完全相同的初始库存。
        result = {}
        for rank, demand in enumerate(queue, start=1):
            allocated = min(remaining, demand["quantity"])  # 允许单笔需求部分满足。
            remaining -= allocated
            result[demand["id"]] = (allocated, rank, remaining)
        allocations[strategy] = result

    rows = []
    # 以 FIFO 为展示基线；右侧逐行显示同一需求在交期策略中的顺序与数量。
    for demand in queues["fifo"]:
        fifo, fifo_rank, fifo_remaining = allocations["fifo"][demand["id"]]
        due, due_rank, due_remaining = allocations["due"][demand["id"]]
        quantity = demand["quantity"]
        rows.append({
            **demand,
            "fifo": fifo, "due": due, "delta": due - fifo,
            "shortage": quantity - fifo,
            "fifo_shortage": quantity - fifo, "due_shortage": quantity - due,
            "fifo_rank": fifo_rank, "due_rank": due_rank,
            "fifo_remaining": fifo_remaining, "due_remaining": due_remaining,
        })

    demand_total = sum(row["quantity"] for row in rows)
    allocated_total = min(available_qty, demand_total)  # 两套策略的总体需求和供给上限一致。
    totals = {
        "demand": demand_total,
        "allocated": allocated_total,
        "shortage": demand_total - allocated_total,
        "fifo_complete": sum(row["fifo"] == row["quantity"] for row in rows),
        "due_complete": sum(row["due"] == row["quantity"] for row in rows),
    }
    return totals, rows

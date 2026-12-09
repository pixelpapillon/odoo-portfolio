"""在同一份库存快照上比较三种分货策略。"""

from bisect import bisect_right
from copy import copy
from itertools import accumulate

STRATEGIES = ("fifo", "due", "complete")
ALGORITHM_VERSION = "2"


class _RemainingDemands:
    """维护尚未扫描的订单，支持快速求需求最小的若干单的合计。"""

    def __init__(self, ordered):
        # 叶节点使用 (数量, ID) 排序，一张订单一个位置。重复数量也可以逐单移除。
        self.size = 1 << (max(1, len(ordered)) - 1).bit_length()
        self.positions = {}
        self.counts = [0] * (2 * self.size)
        self.sums = [0] * (2 * self.size)
        for index, row in enumerate(ordered, self.size):
            self.positions[row["id"]] = index
            self.counts[index] = 1
            self.sums[index] = row["quantity"]
        for index in range(self.size - 1, 0, -1):
            self._pull(index)

    def fork(self):
        # 每次试算独占可变数组，叶子位置表只读共享。
        result = copy(self)
        result.counts = self.counts.copy()
        result.sums = self.sums.copy()
        return result

    def _pull(self, index):
        left = index * 2
        self.counts[index] = self.counts[left] + self.counts[left + 1]
        self.sums[index] = self.sums[left] + self.sums[left + 1]

    def remove(self, demand_id):
        index = self.positions[demand_id]
        self.counts[index] = self.sums[index] = 0
        while index > 1:
            index //= 2
            self._pull(index)

    def minimum_sum(self, count):
        # 左子树对应较小的数量。如果整棵左子树仍不够，取它的总量再向右查。
        if count > self.counts[1]:
            return float("inf")
        if not count:
            return 0
        total = 0
        index = 1
        while index < self.size:
            left = index * 2
            if count > self.counts[left]:
                total += self.sums[left]
                count -= self.counts[left]
                index = left + 1
            else:
                index = left
        return total + self.sums[index]


def _complete_first(due_queue, initial_demands, available_qty, complete_count):
    # 此轮在最大齐套数不变的前提下，让更早交期的订单尽可能先挤进齐套集合。
    needed = complete_count
    selected = []
    unselected = []
    budget = available_qty
    remaining = initial_demands.fork()
    for row in due_queue:
        remaining.remove(row["id"])
        quantity = row["quantity"]
        # 纳入该订单以后，后缀是否还能用最少的库存补齐剩下的目标单数。
        if needed and quantity + remaining.minimum_sum(needed - 1) <= budget:
            selected.append(row)
            budget -= quantity
            needed -= 1
        else:
            unselected.append(row)

    # 齐套集合先分配。余量按承诺交期发给仍欠货的订单。
    return selected + unselected


def _allocate(queue, available_qty):
    remaining = available_qty
    result = {}
    for rank, demand in enumerate(queue, start=1):
        allocated = min(remaining, demand["quantity"])
        remaining -= allocated
        result[demand["id"]] = (allocated, rank, remaining)
    return result


class PreparedAllocation:
    """同一批需求可以换库存反复试算，三个次序与需求前缀只预处理一次。"""

    def __init__(self, demands):
        demands = [dict(row) for row in demands]
        self.fifo_queue = sorted(demands, key=lambda row: (row["ordered_at"], row["id"]))
        self.due_queue = sorted(
            demands,
            key=lambda row: (row["promised_date"], -row["priority"], row["ordered_at"], row["id"]),
        )
        self.by_quantity = sorted(demands, key=lambda row: (row["quantity"], row["id"]))
        self.quantity_rank = {row["id"]: position for position, row in enumerate(self.by_quantity)}
        self.prefix = list(accumulate((row["quantity"] for row in self.by_quantity), initial=0))
        self.remaining_template = _RemainingDemands(self.by_quantity)

    def quote(self, available_qty):
        return _quote(self, available_qty)


def compare_allocation(demands, available_qty):
    """返回逐单结果和共同库存的齐套上界。"""
    return PreparedAllocation(demands).quote(available_qty)


def _quote(prepared, available_qty):
    fifo_queue = prepared.fifo_queue
    due_queue = prepared.due_queue
    quantity_rank = prepared.quantity_rank
    prefix = prepared.prefix
    # 前 k 小的需求是齐套任意 k 单所需的最低库存。
    bound = bisect_right(prefix, available_qty) - 1
    complete_queue = _complete_first(due_queue, prepared.remaining_template, available_qty, bound)
    other_count = max(0, bound - 1)
    allocations = {
        strategy: _allocate(queue, available_qty)
        for strategy, queue in zip(STRATEGIES, (fifo_queue, due_queue, complete_queue))
    }

    # 用同一条需求记录拼出各策略的分配量、顺位、剩余库存和与 FIFO 的差。
    rows = []
    for demand in fifo_queue:
        row = dict(demand)
        quantity = demand["quantity"]
        for strategy in STRATEGIES:
            allocated, rank, remaining = allocations[strategy][row["id"]]
            row[strategy] = allocated
            row[f"{strategy}_rank"] = rank
            row[f"{strategy}_remaining"] = remaining
            row[f"{strategy}_shortage"] = quantity - allocated
        # 强制齐套本单后，用最小的其他需求补足名额。若本单已在最小前缀中，先剔除它。
        if quantity_rank[row["id"]] < other_count:
            minimum_units = prefix[other_count + 1]
        else:
            minimum_units = quantity + prefix[other_count]
        row["forced_full_minimum_units"] = minimum_units
        row["forced_full_extra_units"] = max(0, minimum_units - available_qty)
        row["delta"] = row["due"] - row["fifo"]  # 第一版的消费者仍可读取此字段。
        row["shortage"] = row["fifo_shortage"]
        rows.append(row)

    demand_total = sum(row["quantity"] for row in rows)
    allocated_total = min(available_qty, demand_total)
    totals = {
        "demand": demand_total,
        "allocated": allocated_total,
        "shortage": demand_total - allocated_total,
        "complete_upper_bound": bound,
        "bound_minimum_units": prefix[bound],
        "next_completion_minimum_units": prefix[bound + 1] if bound < len(fifo_queue) else None,
        "complete_units": sum(row["quantity"] for row in rows if row["complete"] == row["quantity"]),
    }
    totals.update({
        f"{strategy}_complete": sum(row[strategy] == row["quantity"] for row in rows)
        for strategy in STRATEGIES
    })
    return totals, rows

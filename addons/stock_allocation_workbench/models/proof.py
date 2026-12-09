"""验证冻结分配证据。验算器不导入生产分配实现。"""

from datetime import date, datetime
from hashlib import sha256
from itertools import accumulate
import json


SNAPSHOT_SCHEMA = 1
POLICY_V2 = sha256(
    b"whole-unit/v2: FIFO(ordered,id); DUE(promised,-priority,ordered,id); "
    b"COMPLETE(max-cardinality,lexicographic-due,due-remainder)"
).hexdigest()
STRATEGIES = ("fifo", "due", "complete")


def canonical_digest(payload):
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def seal_snapshot(inputs, totals, rows, strategy):
    return canonical_digest({
        "inputs": inputs, "totals": totals, "rows": rows, "strategy": strategy, "policy": POLICY_V2,
    })


class _SuffixStock:
    """使用两个 Fenwick 树，独立追踪交期队列后缀的数量分布。"""

    def __init__(self, demands):
        by_size = sorted(demands, key=lambda row: (row["quantity"], row["id"]))
        self.positions = {row["id"]: index for index, row in enumerate(by_size, 1)}
        self.size = len(by_size)
        self.counts = [0] * (self.size + 1)
        self.sums = self.counts.copy()
        self.quantities = [0] + [row["quantity"] for row in by_size]
        self.left = self.size
        for index in range(1, self.size + 1):
            self.counts[index] += 1
            self.sums[index] += self.quantities[index]
            parent = index + (index & -index)
            if parent <= self.size:
                self.counts[parent] += self.counts[index]
                self.sums[parent] += self.sums[index]

    def remove(self, row):
        index = self.positions[row["id"]]
        self.left -= 1
        while index <= self.size:
            self.counts[index] -= 1
            self.sums[index] -= row["quantity"]
            index += index & -index

    def minimum(self, count):
        if count > self.left:
            return float("inf")
        if not count:
            return 0
        # 二进制提升找到目标名次前的前缀，紧接着取剩余所需的叶子。
        index = 0
        total = 0
        step = 1 << (self.size.bit_length() - 1)
        while step:
            candidate = index + step
            if candidate <= self.size and self.counts[candidate] < count:
                index = candidate
                count -= self.counts[candidate]
                total += self.sums[candidate]
            step //= 2
        return total + self.quantities[index + 1]


def _positive_int(value):
    return type(value) is int and value > 0


def _canonical_outcomes(demands, fifo, due, available, bound, rows):
    # 逐个验证被选集合是否保留更早交期单。跳过任何仍可达上界的单都不满足二级目标。
    selected = [row for row in due if rows[row["id"]]["complete"] == row["quantity"]]
    if len(selected) != bound:
        return "cardinality"
    chosen = {row["id"] for row in selected}
    budget, needed = available, bound
    suffix = _SuffixStock(demands)
    for row in due:
        suffix.remove(row)
        fits = needed > 0 and row["quantity"] + suffix.minimum(needed - 1) <= budget
        if fits != (row["id"] in chosen):
            return "lexicographic"
        if fits:
            budget -= row["quantity"]
            needed -= 1

    complete = selected + [row for row in due if row["id"] not in chosen]
    for strategy, queue in zip(STRATEGIES, (fifo, due, complete)):
        remaining = available
        for rank, row in enumerate(queue, 1):
            saved = rows[row["id"]]
            amount = min(remaining, row["quantity"])
            remaining -= amount
            if (saved[strategy], saved[strategy + "_rank"], saved[strategy + "_remaining"],
                    saved[strategy + "_shortage"]) != (amount, rank, remaining, row["quantity"] - amount):
                return "strategy_" + strategy
    return None


def verify_snapshot(inputs, totals, rows, strategy, digest):
    """先核对完整性，再以独立算法复查证书。返回首个失败原因或 None。"""
    try:
        if not digest or seal_snapshot(inputs, totals, rows, strategy) != digest:
            return "digest"
        if inputs["schema"] != SNAPSHOT_SCHEMA or inputs["algorithm_version"] != "2" or strategy not in STRATEGIES:
            return "version"
        batch = inputs["batch"]
        available = batch["available_qty"]
        if (type(available) is not int or available < 0 or batch["unit"] != "whole_unit"
                or any(not _positive_int(batch[key]) for key in ("id", "company_id", "revision"))
                or any(not isinstance(batch[key], str) or not batch[key].strip() for key in ("name", "sku", "warehouse"))
                or not isinstance(inputs["source"]["kind"], str) or not inputs["source"]["kind"]):
            return "input_metadata"
        demands = inputs["demands"]
        ids = [row["id"] for row in demands]
        if not ids or any(not _positive_int(value) for value in ids) or ids != sorted(set(ids)):
            return "input_ids"
        row_fields = {
            key for code in STRATEGIES for key in (code, code + "_rank", code + "_remaining", code + "_shortage")
        } | {"forced_full_minimum_units", "forced_full_extra_units", "delta", "shortage"}
        base_fields = {"id", "reference", "partner", "quantity", "priority", "ordered_at", "promised_date"}
        result_by_id = {row["id"]: row for row in rows}
        if len(rows) != len(ids) or set(result_by_id) != set(ids):
            return "row_ids"
        for row in demands:
            date.fromisoformat(row["promised_date"])
            datetime.fromisoformat(row["ordered_at"])
            if (set(row) != base_fields or not _positive_int(row["quantity"])
                    or type(row["priority"]) is not int or row["priority"] < 0
                    or any(not isinstance(row[field], str) or not row[field] for field in ("reference", "partner"))):
                return "input_row"
            result = result_by_id[row["id"]]
            if (set(result) != (row_fields | base_fields)
                    or any(result[field] != row[field] for field in base_fields)
                    or any(type(result[field]) is not int for field in row_fields)):
                return "result_row"

        sizes = sorted((row["quantity"], row["id"]) for row in demands)
        prefix = list(accumulate((size for size, _ in sizes), initial=0))
        bound = sum(units <= available for units in prefix[1:])
        calculated = {
            "demand": prefix[-1], "allocated": min(available, prefix[-1]),
            "shortage": max(0, prefix[-1] - available), "complete_upper_bound": bound,
            "bound_minimum_units": prefix[bound],
            "next_completion_minimum_units": prefix[bound + 1] if bound < len(demands) else None,
            "complete_units": sum(row["quantity"] for row in rows if row["complete"] == row["quantity"]),
            **{code + "_complete": sum(row[code] == row["quantity"] for row in rows) for code in STRATEGIES},
        }
        if canonical_digest(totals) != canonical_digest(calculated):
            return "bounds_or_totals"
        fifo = sorted(demands, key=lambda row: (row["ordered_at"], row["id"]))
        due = sorted(demands, key=lambda row: (row["promised_date"], -row["priority"], row["ordered_at"], row["id"]))
        if [row["id"] for row in rows] != [row["id"] for row in fifo]:
            return "row_order"
        issue = _canonical_outcomes(demands, fifo, due, available, bound, result_by_id)
        if issue:
            return issue
        needed = max(0, bound - 1)
        for index, (quantity, demand_id) in enumerate(sizes):
            row = result_by_id[demand_id]
            minimum = prefix[needed + 1] if index < needed else quantity + prefix[needed]
            if (row["forced_full_minimum_units"], row["forced_full_extra_units"],
                    row["delta"], row["shortage"]) != (
                    minimum, max(0, minimum - available), row["due"] - row["fifo"], row["fifo_shortage"]):
                return "counterfactual_or_delta"
    except (TypeError, KeyError, IndexError, ValueError, AttributeError):
        return "malformed"
    return None

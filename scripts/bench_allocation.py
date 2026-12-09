"""用固定夹具比较分配策略并测量纯 Python 计算时间。"""

from argparse import ArgumentParser
from itertools import product
from pathlib import Path
from random import Random
from runpy import run_path
from statistics import median
from time import perf_counter_ns

ALGORITHM_FILE = Path(__file__).resolve().parents[1] / "addons/stock_allocation_workbench/models/allocation.py"
engine = run_path(str(ALGORITHM_FILE))
compare_allocation = engine["compare_allocation"]
PreparedAllocation = engine["PreparedAllocation"]


def make_demands(quantities, seed):
    rng = Random(seed)
    return [
        {"id": index + 1, "quantity": quantity, "ordered_at": index,
         "promised_date": rng.randrange(60), "priority": rng.randrange(4)}
        for index, quantity in enumerate(quantities)
    ]


def benchmark(size, repeats):
    def measure(name, quantities, capacity):
        demands = make_demands(quantities, seed=20261209)
        if name == "大单先到期":
            # 故意让需求最大的一批单最先到期，迫使可行性查询排除多笔候选。
            for rank, row in enumerate(demands):
                row["promised_date"] = rank
        samples = []
        for _ in range(repeats):
            started = perf_counter_ns()
            totals, _rows = compare_allocation(demands, capacity)
            samples.append((perf_counter_ns() - started) / 1_000_000)
        print(
            f"| {name} | {size:,} | {capacity:,} | "
            f"{totals['fifo_complete']:,} | {totals['due_complete']:,} | {totals['complete_complete']:,} | "
            f"{median(samples):.2f} | {max(samples):.2f} |"
        )

    rng = Random(20261209)
    mixed = [rng.randint(1, 100) for _ in range(size)]
    large_first = [10_000] * (size // 2) + [1] * (size - size // 2)
    measure("混合数量", mixed, sum(mixed) // 3)
    measure("等量高并列", [40] * size, size * 20)
    measure("大单先到期", large_first, size - size // 2)


def benchmark_supply_sweep(size, repeats):
    rng = Random(20261209)
    quantities = [rng.randint(1, 100) for _ in range(size)]
    demands = make_demands(quantities, seed=20261209)
    anchor = sum(quantities) // 3
    supplies = [max(0, anchor + offset) for offset in (-3, -2, -1, 0, 1, 2, 3)]

    def fresh():
        return [compare_allocation(demands, supply) for supply in supplies]

    def reused():
        prepared = PreparedAllocation(demands)
        return [prepared.quote(supply) for supply in supplies]

    samples = {fresh: [], reused: []}
    assert fresh() == reused(), "Reused preparation changed a scenario output."
    for turn in range(repeats):
        methods = (fresh, reused) if turn % 2 == 0 else (reused, fresh)
        for method in methods:
            started = perf_counter_ns()
            result = method()
            samples[method].append((perf_counter_ns() - started) / 1_000_000)
            assert len(result) == len(supplies)
            del result
    print(f"{size:,} demands / {len(supplies)} scenarios / median: "
          f"fresh {median(samples[fresh]):.2f} ms; reuse {median(samples[reused]):.2f} ms")


def count_exhaustive_cases():
    return sum(sum(quantities) + 2 for size in range(1, 6) for quantities in product((1, 2, 3), repeat=size))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 1_000, 10_000])
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--supply-sweep", action="store_true")
    args = parser.parse_args()
    if args.repeats < 1 or any(size < 1 for size in args.sizes):
        parser.error("规模和重复次数必须为正整数")
    if args.supply_sweep:
        for size in args.sizes:
            benchmark_supply_sweep(size, args.repeats)
        raise SystemExit(0)
    print(f"独立穷举回归覆盖 {count_exhaustive_cases():,} 个输入库存场景")
    print("| 夹具 | 需求行 | 供给 | FIFO 齐套 | 交期齐套 | 最大齐套 | 中位毫秒 | 最大毫秒 |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for size in args.sizes:
        benchmark(size, args.repeats)

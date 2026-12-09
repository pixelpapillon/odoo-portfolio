"""Small exact counterexamples to greedy service claims and interchangeable objectives."""

from itertools import product
from pprint import pprint


def fifo_complete(supply, demands):
    count = 0
    for demand in demands:
        taken = min(supply, demand)
        count += taken == demand
        supply -= taken
    return count


def feasible_subsets(supply, demands):
    return [
        mask
        for mask in product((0, 1), repeat=len(demands))
        if sum(qty * chosen for qty, chosen in zip(demands, mask)) <= supply
    ]


def shortest_counterexample():
    for size in range(1, 5):
        for supply in range(1, 5):
            for demands in product(range(1, 5), repeat=size):
                complete = fifo_complete(supply, demands)
                bound = max(map(sum, feasible_subsets(supply, demands)))
                if complete < bound:
                    return supply, demands, complete, bound
    raise AssertionError("A counterexample must exist")


def pareto_front(supply, demands, contribution):
    # 只把完整交付计入贡献。分批交付可计收益的合同需要另一套模型。
    points = {
        (sum(mask), sum(value * chosen for value, chosen in zip(contribution, mask)))
        for mask in feasible_subsets(supply, demands)
    }
    return sorted(p for p in points if not any(q != p and q[0] >= p[0] and q[1] >= p[1] for q in points))


def max_complete_at(supply, demands):
    return max(map(sum, feasible_subsets(supply, demands)))


if __name__ == "__main__":
    example = shortest_counterexample()
    assert example == (1, (2, 1), 0, 1)
    frontier = pareto_front(4, (4, 2, 2), (100, 30, 30))
    assert frontier == [(1, 100), (2, 60)]
    needs = (4, 2, 2)
    sensitivity = {capacity: max_complete_at(capacity, needs) for capacity in range(9)}
    assert sensitivity == {0: 0, 1: 0, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2, 7: 2, 8: 3}
    pprint({"minimal_fifo_counterexample": example, "count_vs_contribution_frontier": frontier,
            "max_completed_by_capacity": sensitivity})

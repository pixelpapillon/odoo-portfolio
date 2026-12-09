"""Independent property tests over the pure allocation algorithm."""

from datetime import date, datetime, timedelta
from itertools import product
from pathlib import Path
import runpy

from hypothesis import given, settings, strategies as st

SOURCE = Path(__file__).resolve().parents[1] / "addons/stock_allocation_workbench/models/allocation.py"
engine = runpy.run_path(SOURCE)
compare_allocation = engine["compare_allocation"]
STRATEGIES = engine["STRATEGIES"]


@st.composite
def allocation_inputs(draw):
    orders = draw(st.lists(st.tuples(
        st.integers(1, 60),
        st.integers(0, 14),
        st.integers(0, 14),
        st.integers(0, 3),
    ), min_size=0, max_size=9))
    demands = [
        {
            "id": index, "quantity": units, "ordered_at": datetime(2026, 1, 1) + timedelta(days=ordered),
            "promised_date": date(2026, 2, 1) + timedelta(days=due), "priority": priority,
        }
        for index, (units, ordered, due, priority) in enumerate(orders, start=1)
    ]
    capacity = draw(st.integers(0, sum(row["quantity"] for row in demands) + 15))
    return demands, capacity


def priority_order(demands):
    return sorted(demands, key=lambda row: (row["promised_date"], -row["priority"], row["ordered_at"], row["id"]))


def brute_force_full_orders(demands, capacity):
    ordered = priority_order(demands)
    feasible = (
        mask for mask in product((0, 1), repeat=len(ordered))
        if sum(row["quantity"] for row, picked in zip(ordered, mask, strict=True) if picked) <= capacity
    )
    return max(feasible, key=lambda mask: (sum(mask), mask))


@settings(max_examples=240, deadline=None, derandomize=True)
@given(allocation_inputs())
def test_exact_priority_and_conservation(case):
    demands, capacity = case
    totals, alloc = compare_allocation(demands, capacity)
    optimum = brute_force_full_orders(demands, capacity)
    actual = tuple(int(row["complete"] == row["quantity"]) for row in priority_order(alloc))
    assert actual == optimum
    assert sum(actual) == totals["complete_upper_bound"]
    for strategy in STRATEGIES:
        assert sum(row[strategy] for row in alloc) == min(capacity, totals["demand"])
        assert sorted(row[f"{strategy}_rank"] for row in alloc) == list(range(1, len(demands) + 1))
        for row in alloc:
            assert 0 <= row[strategy] <= row["quantity"]
            assert row[f"{strategy}_shortage"] + row[strategy] == row["quantity"]


@settings(max_examples=160, deadline=None, derandomize=True)
@given(allocation_inputs())
def test_input_order_invariance_and_capacity_monotonicity(case):
    demands, capacity = case
    snapshot = [row.copy() for row in demands]
    totals, rows = compare_allocation(demands, capacity)
    assert compare_allocation(list(reversed(demands)), capacity) == (totals, rows)
    assert demands == snapshot
    more_stock, _ = compare_allocation(demands, capacity + 1)
    assert totals["complete_upper_bound"] <= more_stock["complete_upper_bound"] <= totals["complete_upper_bound"] + 1
    assert 0 <= more_stock["allocated"] - totals["allocated"] <= 1


@settings(max_examples=180, deadline=None, derandomize=True)
@given(allocation_inputs())
def test_forced_order_threshold_against_exhaustive_cost(case):
    demands, capacity = case
    totals, rows = compare_allocation(demands, capacity)
    target = max(1, totals["complete_upper_bound"])
    for index, row in enumerate(rows):
        feasible_costs = (
            sum(order["quantity"] * chosen for order, chosen in zip(rows, mask, strict=True))
            for mask in product((0, 1), repeat=len(rows))
            if mask[index] and sum(mask) == target
        )
        minimum = min(feasible_costs)
        assert row["forced_full_minimum_units"] == minimum
        assert row["forced_full_extra_units"] == max(0, minimum - capacity)


@settings(max_examples=180, deadline=None, derandomize=True)
@given(allocation_inputs(), st.integers(0, 600))
def test_prepared_supply_quote_matches_fresh_calculation(case, alternate):
    demands, capacity = case
    prepared = engine["PreparedAllocation"](demands)
    first = prepared.quote(capacity)
    assert prepared.quote(alternate) == compare_allocation(demands, alternate)
    assert prepared.quote(capacity) == first
    assert first == compare_allocation(demands, capacity)


proof = runpy.run_path(SOURCE.with_name("proof.py"))


def _frozen_case(demands, capacity):
    rows = [
        dict(row, reference=f"SO-{row['id']}", partner="Fixture", promised_date=row["promised_date"].isoformat(),
             ordered_at=row["ordered_at"].isoformat(sep=" "))
        for row in demands
    ]
    inputs = {
        "schema": 1, "algorithm_version": "2", "source": {"kind": "manual"},
        "batch": {"id": 1, "revision": 1, "company_id": 1, "name": "Fixture", "sku": "SKU",
                  "warehouse": "W", "available_qty": capacity, "unit": "whole_unit"},
        "demands": rows,
    }
    return inputs, *compare_allocation(rows, capacity)


@settings(max_examples=180, deadline=None, derandomize=True)
@given(allocation_inputs())
def test_independent_verifier_accepts_valid_evidence(case):
    demands, capacity = case
    if not demands:
        return
    inputs, totals, rows = _frozen_case(demands, capacity)
    digest = proof["seal_snapshot"](inputs, totals, rows, "complete")
    assert proof["verify_snapshot"](inputs, totals, rows, "complete", digest) is None


def test_verifier_rejects_redigested_but_incorrect_lexicographic_choice():
    demands = [
        {"id": i, "quantity": 5, "priority": 0, "ordered_at": datetime(2026, 1, 1),
         "promised_date": date(2026, 2, i)}
        for i in (1, 2)
    ]
    inputs, totals, rows = _frozen_case(demands, 5)
    digest = proof["seal_snapshot"](inputs, totals, rows, "complete")
    # Keep conservation, full count, and completion units correct, but fully serve the later order.
    for key in ("complete", "complete_rank", "complete_remaining", "complete_shortage"):
        rows[0][key], rows[1][key] = rows[1][key], rows[0][key]
    assert proof["verify_snapshot"](inputs, totals, rows, "complete", digest) == "digest"
    forged_digest = proof["seal_snapshot"](inputs, totals, rows, "complete")
    assert proof["verify_snapshot"](inputs, totals, rows, "complete", forged_digest) == "lexicographic"
    bad_bound = dict(totals, complete_upper_bound=2)
    forged_digest = proof["seal_snapshot"](inputs, bad_bound, rows, "complete")
    assert proof["verify_snapshot"](inputs, bad_bound, rows, "complete", forged_digest) == "bounds_or_totals"

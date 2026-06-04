from orchestra.budget import BudgetManager
from orchestra.types import TokenUsage


def test_token_usage_add_and_total():
    a = TokenUsage(prompt=10, completion=5)
    b = TokenUsage(prompt=3, completion=2)
    c = a + b
    assert c.prompt == 13 and c.completion == 7 and c.total == 20


def test_allocation_reserves_compose_budget():
    bm = BudgetManager(total=1000, reserve_for_compose=250)
    # 750 available across 3 children -> 250 each
    assert bm.allocate(3) == 250


def test_allocation_never_zero():
    bm = BudgetManager(total=10, reserve_for_compose=9)
    assert bm.allocate(5) >= 1


def test_charge_tracks_remaining():
    bm = BudgetManager(total=1000)
    bm.charge(TokenUsage(prompt=100, completion=50))
    assert bm.spent.total == 150
    assert bm.remaining == 850


def test_can_afford_gates_on_remaining():
    bm = BudgetManager(total=100)
    assert bm.can_afford(50) is True
    bm.charge(TokenUsage(prompt=60, completion=30))  # spent 90 -> remaining 10
    assert bm.can_afford(50) is False
    assert bm.can_afford(10) is True


def test_remaining_can_go_negative_but_can_afford_is_false():
    bm = BudgetManager(total=50)
    bm.charge(TokenUsage(prompt=40, completion=40))  # spent 80 -> remaining -30
    assert bm.remaining == -30
    assert bm.can_afford(1) is False


def test_try_reserve_is_atomic_and_bounds_commitments():
    bm = BudgetManager(total=100)
    assert bm.available == 100
    assert bm.try_reserve(60) is True       # 60 reserved
    assert bm.available == 40
    assert bm.try_reserve(60) is False      # can't double-commit the same headroom
    assert bm.available == 40               # failed reserve doesn't mutate
    assert bm.try_reserve(40) is True       # exactly fits
    assert bm.available == 0
    assert bm.try_reserve(1) is False


def test_reserve_release_reconciles_with_charge():
    bm = BudgetManager(total=100)
    bm.try_reserve(50)
    assert bm.available == 50
    bm.release(50)                          # reservation reconciled...
    bm.charge(TokenUsage(prompt=30, completion=10))  # ...then real usage charged
    assert bm.available == 60
    assert bm.remaining == 60


def test_allocate_uses_live_remaining_not_total():
    bm = BudgetManager(total=1000, reserve_for_compose=250)
    bm.charge(TokenUsage(prompt=400, completion=300))  # 700 already spent (e.g. planning)
    # live headroom = (1000-700) - 250 = 50, across 2 children -> 25 each
    assert bm.allocate(2) == 25

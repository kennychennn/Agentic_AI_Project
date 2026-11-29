"""組員二負責：基準排程、可行性計算與小規模搜尋。"""
from itertools import permutations
from src.contracts import Order, ScheduledOrder, ScheduleResult


def evaluate(order_sequence: tuple[Order, ...], settings: dict, method: str) -> ScheduleResult:
    clock = settings["shift_start_minute"]
    family = settings["initial_family"]
    items = []
    setups = 0
    setup_total = 0
    for order in order_sequence:
        setup = settings["changeover_minutes"] if order.family != family else 0
        if setup:
            setups += 1
            setup_total += setup
        start = max(clock + setup, order.material_ready_minute)
        finish = start + order.duration_minutes
        late = max(0, finish - order.due_minute)
        items.append(ScheduledOrder(order.order_id, order.family, start, finish,
                                    order.due_minute, late, setup))
        clock = finish
        family = order.family
    feasible = clock <= settings["shift_end_minute"]
    return ScheduleResult(method, tuple(items), sum(x.tardiness_minutes for x in items),
                          setups, setup_total, feasible)


def build_schedules(orders: tuple[Order, ...], settings: dict):
    baseline_order = tuple(sorted(orders, key=lambda order: (order.due_minute, order.order_id)))
    baseline = evaluate(baseline_order, settings, "依交期排序")
    candidates = [evaluate(sequence, settings, "搜尋排程") for sequence in permutations(orders)]
    feasible_candidates = [result for result in candidates if result.feasible]
    if not feasible_candidates:
        raise ValueError("目前資料沒有符合班別時間的排程")
    best = min(feasible_candidates,
               key=lambda result: (result.total_tardiness_minutes,
                                   result.setup_minutes,
                                   tuple(item.order_id for item in result.items)))
    return baseline, best

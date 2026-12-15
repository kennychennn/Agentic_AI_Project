"""Local repairs and change accounting relative to the last published plan."""
from collections import Counter, defaultdict
from copy import copy

from .decoder import Decoder


def start(row):
    return row["ps"] if row["cs"] is None else row["cs"]


def assignments(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["order"]].append((r["press"], r["qty"], r["cs"], r["ps"], r["pe"]))
    return {k: sorted(v, key=lambda b: (b[3], b[0])) for k, v in groups.items()}


def changes(before, after, now):
    # Count a near-term change only if a changed batch is in the next day.
    # A finished batch on the same order must not affect this count.
    modified = sorted(o for o in before if before[o] != after.get(o))
    imminent = []
    for o in modified:
        diff = set(before[o]) ^ set(after.get(o, ()))
        if any((cs if cs is not None else ps) < now + 1440 and pe > now
               for _, _, cs, ps, pe in diff):
            imminent.append(o)
    return modified, sorted(after.keys() - before.keys()), imminent


STRATEGIES = ("vip_first", "balanced", "delivery_first", "cost_first", "stability_first")


def priority(metrics, modified, imminent, strategy, change_budget=4):
    """Return a lexicographic key. Lower is better. All policies protect volume."""
    missing, a_late, late, hours, molds, kg, setup = metrics
    disruption = modified + imminent
    # One point equals 12 hours. Scale by 120 to compare integer tenths of hours.
    points = 120 * (change_budget * (late + 7 * a_late) + disruption) + round(hours * 10)
    # Use operational KPIs to break ties deterministically.
    secondary = (disruption, modified, hours, molds, kg, setup)
    order = {
        "vip_first": (a_late, points, late, *secondary),
        "balanced": (points, a_late, late, *secondary),
        "delivery_first": (late, hours, a_late, points, disruption, modified, molds, kg, setup),
        "cost_first": (setup, kg, molds, points, a_late, late, disruption, modified, hours),
        "stability_first": (imminent, modified, points, a_late, late, hours, molds, kg, setup),
    }
    return (missing, *order[strategy])



def objective_for(problem, previous, strategy, change_budget=4):
    """Compare every trial to the same baseline, never to the last trial."""
    if strategy not in STRATEGIES:
        raise ValueError("未知排程策略")
    before = assignments(previous)

    def evaluate(rows):
        modified, _, imminent = changes(before, assignments(rows), problem.now)
        return priority(problem.score(rows), len(modified), len(imminent),
                        strategy, change_budget)

    return evaluate


def ranking(problem, rows, modified, imminent, change_budget, protect_a):
    strategy = "vip_first" if protect_a else "balanced"
    return priority(problem.score(rows), len(modified), len(imminent), strategy, change_budget)


def release_conflicts(checker, problem, previous, future, reserved=()):
    """Keep valid future batches on both sides of a hole, repairing their setups."""
    now, data = problem.now, problem.data
    last = {p: d["sku"] for p, d in data["init"].items()}
    for row in problem.frozen:
        last[row["press"]] = row["sku"]
    fixed = [dict(r) for r in sorted([*future, *reserved], key=lambda x: x["ps"])]
    # Every retry drops at least one future batch. Never remove a frozen row.
    for _ in range(len(fixed) + 1):
        prev = last.copy()
        keep = []
        for row in fixed:
            p, sku = row["press"], row["sku"]
            setup = int(problem.change[prev[p], sku][1])
            if row["ps"] - setup < now:
                continue
            row["cs"] = row["ps"] - setup if setup else None
            keep.append(row)
            prev[p] = sku
        rows = problem.frozen + keep
        errors, _, _ = checker.check(data, [r.copy() for r in rows], previous, now)
        if not errors:
            return rows
        bad = {v["列"] for v in errors}
        # R11 names a shift rather than an individual batch. Release a
        # competing machine in that shift, never the protected insert.
        if any(v["規則"] == "R11" for v in errors):
            for shift, cap in data["op_cap"].items():
                running = [r for r in rows if r["ps"] < (shift + 1) * 480
                           and r["pe"] > shift * 480]
                if len({r["press"] for r in running}) > cap:
                    locked = {r["press"] for r in running if start(r) < now or r["line"] < 0}
                    movable = [r for r in running if r["press"] not in locked]
                    if movable:
                        machine = max(movable, key=lambda r: problem.orders[r["order"]]["due"])["press"]
                        bad.update(r["line"] for r in movable if r["press"] == machine)
        if any(r["line"] in bad for r in reserved):
            return None
        fixed = [r for r in keep if r["line"] not in bad]
        if len(fixed) == len(keep):
            return None
    return None


def repair_seeds(problem, previous, event, urgent_plan):
    target = event["row"]["工單編號"]
    future = []
    remaining = Counter(problem.pending)
    for r in sorted(previous, key=lambda row: row["ps"]):
        if start(r) < problem.now:
            continue
        p, o = r["press"], r["order"]
        if any(start(r) < end and r["pe"] > begin
               for begin, end, _ in problem.data["down"].get(p, ())):
            continue
        # Retain the earliest committed quantities when an order shrinks.
        qty = min(remaining[o], r["qty"])
        if qty <= 0:
            continue
        remaining[o] -= qty
        row = dict(r, qty=qty, ps=int(r["ps"]), pe=int(r["pe"]))
        if qty < r["qty"]:
            row["pe"] = row["ps"] + problem.minutes(r["sku"], qty)
        future.append(row)
    yield "保留可行批次", future, []
    if event["kind"] == "物料到貨延遲":
        lot = problem.data["lots"][event["row"]["到貨批號"]]
        uses = {sku for sku, bom in problem.bom.items()
                if any(mat == lot["mat"] for mat, _ in bom)}
        yield "物料到貨前重排", [r for r in future if r["sku"] not in uses or
                              r["ps"] >= lot["t"]], []
        yield "受影響料號重排", [r for r in future if r["sku"] not in uses], []
    if not target or event["kind"] == "訂單減量":
        return
    order = problem.orders[target]
    sku = order["sku"]
    fam = problem.sku[sku]["family"]
    other = [r for r in future if r["order"] != target]
    if len(other) != len(future):
        yield "單筆交期調整", other, []
    same = [r for r in other if problem.sku[r["sku"]]["family"] == fam]
    if same:
        yield "同模具族重排", [r for r in other if r not in same], []
    # Overlay target slots from a fast dispatch or the global VNS solution.
    if target in problem.pending:
        for plan in (urgent_plan, Decoder(problem).decode([target], 0, 80)):
            reserved = [dict(r, line=-j) for j, r in enumerate(plan, 1)
                        if r["order"] == target and start(r) >= problem.now]
            if sum(r["qty"] for r in reserved) != problem.pending[target]:
                continue
            end = max(r["pe"] for r in reserved)
            for free_material in (False, True):
                kept = []
                materials = {m for m, _ in problem.bom[sku]}
                for r in other:
                    if start(r) < end and (problem.sku[r["sku"]]["family"] == fam or
                            any(r["press"] == b["press"] and start(r) < b["pe"]
                                and r["pe"] > start(b) for b in reserved)):
                        continue
                    if free_material and r["ps"] < end and problem.orders[r["order"]]["prio"] != "A":
                        if any(m in materials for m, _ in problem.bom[r["sku"]]):
                            continue
                    kept.append(r)
                yield "預留急單時段", kept, reserved
    # Try opening a short interval on one compatible machine at a time.
    # Also release batches competing for the target mold in that interval.
    until = min(problem.horizon, max(problem.now + 480, int(order["due"])))
    window = [r for r in other if start(r) < until]
    mold_lines = {r["line"] for r in same if start(r) < until}
    for p in problem.eligible[sku]:
        free = {r["line"] for r in window if r["press"] == p} | mold_lines
        if free:
            yield f"局部空檔 {p}", [r for r in other if r["line"] not in free], []


def local_plans(checker, problem, previous, event, urgent_plan):
    target = event["row"]["工單編號"]
    seen = set()
    for label, future, reserved in repair_seeds(problem, previous, event, urgent_plan):
        key = (tuple(r["line"] for r in future),
               tuple((r["press"], r["ps"], r["qty"]) for r in reserved))
        if key in seen:
            continue
        seen.add(key)
        kept = release_conflicts(checker, problem, previous, future, reserved)
        if kept is None:
            continue
        # Share immutable eligibility and changeover tables across repairs.
        sub = copy(problem)
        sub.frozen = sorted(kept, key=lambda r: r["ps"])
        done = Counter()
        for row in kept:
            done[row["order"]] += row["qty"]
        sub.pending = {o: d["qty"] - done[o] for o, d in sub.orders.items()
                       if d["qty"] > done[o]}
        seq = sorted(sub.pending, key=lambda o: (o != target, sub.orders[o]["prio"] != "A",
                                                 sub.orders[o]["due"], o))
        if not seq:
            yield label, kept
            continue
        for bias, limit in [(0, 40), (2, 80), (6, 160)]:
            yield label, Decoder(sub).decode(seq, bias, limit)

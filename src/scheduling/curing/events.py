"""Replay course incidents against each immediately preceding schedule."""
import argparse
from collections import Counter, defaultdict
import json
from math import floor
from pathlib import Path

from .course import dataset, export
from .decoder import Decoder, Problem
from .search import solve
from .stability import assignments, changes, local_plans, ranking


def freeze(data, rows, event):
    at = event["t"]
    frozen = []
    for original in rows:
        start = original["cs"] if original["cs"] is not None else original["ps"]
        if start >= at:
            continue
        row = original.copy()
        for key in ("cs", "ps", "pe"):
            if row[key] is not None:
                row[key] = int(row[key])
        if (event["kind"] == "機台故障" and event["row"]["機台"] == row["press"]
                and row["pe"] > at):
            spec = data["sku"][row["sku"]]
            completed = floor((at - row["ps"]) / spec["cycle"]) * spec["per"]
            if completed <= 0:
                raise ValueError(f"{event['id']} 中斷 {row['order']}，尚未完成首模，"
                                 "R1 與 R14 無法同時保留零產量批次，需要人工處理。")
            row["qty"] = min(row["qty"], completed)
            row["pe"] = int(at)
        frozen.append(row)
    return frozen


def bottleneck_plans(problem):
    """Prioritize highly loaded molds using only demand known at this event."""
    loads = Counter()
    families = {}
    for o, qty in problem.pending.items():
        s = problem.orders[o]["sku"]
        families[o] = problem.sku[s]["family"]
        loads[families[o]] += problem.minutes(s, qty)
    available = Counter()
    for f in loads:
        available[f] = sum(max(0, problem.horizon - max(problem.now, t))
                           for t in problem.data["mold"][f])
    for row in problem.frozen:
        f = problem.sku[row["sku"]]["family"]
        available[f] -= max(0, row["pe"] - problem.now)
    tight = {f for f in loads if loads[f] >= 0.8 * available[f]}
    if not tight:
        return
    for limit in (80, 160, 300):
        def key(o):
            d = problem.orders[o]
            f = families[o]
            if f in tight:
                return (0, f, d["prio"] != "A", d["sku"], d["due"])
            return (1, d["due"] - (2880 if d["prio"] == "A" else 0)
                    - problem.minutes(d["sku"], problem.pending[o]), o)
        seq = sorted(problem.pending, key=key)
        yield Decoder(problem).decode(seq, 6, limit)


def repair(checker, problem, previous, event):
    """Keep machine prefixes, release conflicting suffixes, fill remaining lots."""
    data, at = problem.data, problem.now
    future = []
    for r in previous:
        start = r["cs"] if r["cs"] is not None else r["ps"]
        if start >= at:
            future.append({**r, "cs": None if r["cs"] is None else int(r["cs"]),
                           "ps": int(r["ps"]), "pe": int(r["pe"])})
    # Cut at the first incompatible batch of each machine. Removing a suffix
    # preserves every earlier predecessor, setup and material reservation.
    cutoff = defaultdict(lambda: problem.horizon)
    for _ in range(len(future) + 1):
        kept = [r for r in future if r["ps"] < cutoff[r["press"]]]
        retained = problem.frozen + kept
        violations, _, _ = checker.check(data, [r.copy() for r in retained], previous, at)
        if not violations:
            break
        cuts = []
        for v in violations:
            candidates = [r for r in kept if r["line"] == v["列"]]
            if v["規則"] == "R13":
                candidates = [r for r in kept if r["order"] == v["工單"]]
            cuts.extend(candidates)
        if not cuts:
            return
        for r in cuts:
            p = r["press"]
            cutoff[p] = min(cutoff[p], r["ps"])

    target = event["row"]["料號"]
    if not target and event["row"]["工單編號"]:
        target = data["orders"][event["row"]["工單編號"]]["sku"]
    alternatives = [retained]
    if target:
        family = problem.sku[target]["family"]
        for r in kept:
            if problem.sku[r["sku"]]["family"] == family:
                cutoff[r["press"]] = min(cutoff[r["press"]], r["ps"])
        alternatives.append(problem.frozen + [r for r in kept if r["ps"] < cutoff[r["press"]]])
    for prefix in alternatives:
        sub = Problem(checker, data, prefix, at)
        seq = sorted(sub.pending, key=lambda o: (o != event["row"]["工單編號"],
                                                 sub.orders[o]["prio"] != "A", sub.orders[o]["due"]))
        for bias, limit in [(0, 80), (4, 160), (8, 300)]:
            yield Decoder(sub).decode(seq, bias, limit)


def event_candidates(checker, problem, previous, event, full_plan):
    """Combine the VNS proposal with local repairs and a feasible baseline."""
    data, at = problem.data, problem.now
    violations, _, _ = checker.check(data, [r.copy() for r in previous], previous, at)
    candidates = [("完整重排", full_plan)]
    candidates.extend(("機台後段重排", plan) for plan in repair(checker, problem, previous, event))
    candidates.extend(("高負載模具優先", plan) for plan in bottleneck_plans(problem))
    candidates.extend(local_plans(checker, problem, previous, event, full_plan))
    if not violations:
        candidates.insert(0, ("沿用原排程", previous))
    return candidates


def replay(checker, folder, last, iterations, seed, change_budget=4, protect_a=True):
    report = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    previous = checker.read_schedule(folder / (report["selected"] + ".csv"))
    dest = folder / ("events_stable" if protect_a else "events_balanced")
    dest.mkdir(exist_ok=True)
    history = []
    for i in range(1, last + 1):
        name = f"E{i:02}"
        data = checker.load_data(event_id=name)
        event = data["events"][-1]
        at = event["t"]
        frozen = freeze(data, previous, event)
        problem = Problem(checker, data, frozen, at)
        _, best, _ = solve(problem, iterations, seed + i)
        candidates = event_candidates(checker, problem, previous, event, best.rows)
        before = assignments(previous)

        def rank(candidate):
            modified, _, imminent = changes(before, assignments(candidate[1]), at)
            return ranking(problem, candidate[1], modified, imminent, change_budget, protect_a)

        for strategy, rows in sorted(candidates, key=rank):
            numbered = [dict(r, line=j) for j, r in enumerate(rows, 2)]
            errors, _, _ = checker.check(data, numbered, previous, at)
            if not errors:
                break
        else:
            raise ValueError(f"{name} 找不到通過檢核的候選班表")
        kpi = export(checker, data, rows, dest, name, previous, at)
        modified, added, imminent = changes(before, assignments(rows), at)
        changed = sorted(modified + added)
        history.append(dict(event=name, time=checker.ts(at), description=event["row"]["說明"],
                            strategy=strategy, change_budget=change_budget, seed=seed+i,
                            protect_a=protect_a,
                            iterations=iterations, modified_orders=modified, added_orders=added,
                            imminent_changes=imminent,
                            frozen_batches=len(frozen), changed_orders=changed, kpi=kpi))
        (dest / "history.json").write_text(
            json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        previous = checker.read_schedule(dest / f"{name}.csv")


def main():
    parser = argparse.ArgumentParser(description="以已輸出的建議排程為起點，依序重排 E01～E10")
    parser.add_argument("--archive", type=Path, default=Path("data/輪胎智慧生產排程.zip"))
    parser.add_argument("--out", type=Path, default=Path("outputs/curing"))
    parser.add_argument("--through", type=int, choices=range(1, 11), default=10)
    parser.add_argument("--iterations", type=int, help="預設 A 級優先 120 次，平衡模式 60 次")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--balanced", action="store_true", help="以八倍權重計算 A 級逾期，允許交期和異動數互換")
    parser.add_argument("--change-budget", type=int, default=4,
                        help="每減少一張未準時工單的等值異動數，24 小時內的異動加倍")
    args = parser.parse_args()
    if args.iterations is None:
        args.iterations = 60 if args.balanced else 120
    if args.iterations < 0:
        parser.error("搜尋次數不可為負數")
    if args.change_budget < 1:
        parser.error("--change-budget 必須為正整數")
    with dataset(args.archive) as (checker, _):
        replay(checker, args.out, args.through, args.iterations, args.seed,
               args.change_budget, not args.balanced)


if __name__ == "__main__":
    main()

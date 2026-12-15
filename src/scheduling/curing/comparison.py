"""Compare two consecutive-event replays starting with the same published CSV."""
import argparse
import csv
import json
from pathlib import Path

from .course import dataset
from .stability import assignments, changes


def measures(checker, directory, initial, steps):
    before = assignments(initial)
    metrics = []
    for step in steps:
        name = step["event"]
        rows = checker.read_schedule(directory / f"{name}.csv")
        after = assignments(rows)
        modified, added, imminent = changes(before, after, checker.tm(step["time"]))
        kpi = step["kpi"]
        metrics.append({
            "既有工單異動": len(modified), "新增工單": len(added),
            "24小時內異動": len(imminent), "準時工單數": kpi["準時工單數"],
            "準時率": f'{kpi["準時率"]:.2%}', "A級準時率": f'{kpi["A級工單準時率"]:.2%}',
            "延遲小時": kpi["延遲總時數"], "未排條數": kpi["未排產條數"],
            "違規數": kpi["違規數"],
        })
        before = after
    return metrics


def compare(checker, folder, balanced=False):
    original = folder / "events"
    stable = folder / ("events_balanced" if balanced else "events_stable")
    report = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    first = checker.read_schedule(folder / (report["selected"] + ".csv"))
    steps = json.loads((stable / "history.json").read_text(encoding="utf-8"))
    old_steps = json.loads((original / "history.json").read_text(encoding="utf-8"))[:len(steps)]
    if [(s["event"], s["time"]) for s in old_steps] != [(s["event"], s["time"]) for s in steps]:
        raise ValueError("兩版的事件及時間不同，無法比較")
    old = measures(checker, original, first, old_steps)
    new = measures(checker, stable, first, steps)
    output = []
    for step, a, b in zip(steps, old, new):
        row = {"事件": step["event"], "策略": step["strategy"]}
        for key in a:
            row["原版" + key] = a[key]
            row["新版" + key] = b[key]
        output.append(row)
    with (stable / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=output[0].keys())
        writer.writeheader()
        writer.writerows(output)
    for key in ("既有工單異動", "新增工單", "24小時內異動", "違規數"):
        print(key, sum(r[key] for r in old), "→", sum(r[key] for r in new))


def main():
    parser = argparse.ArgumentParser(description="比較原版與穩定重排，兩版須使用同一份初始班表")
    parser.add_argument("--archive", type=Path, default=Path("data/輪胎智慧生產排程.zip"))
    parser.add_argument("--out", type=Path, default=Path("outputs/curing"))
    parser.add_argument("--balanced", action="store_true", help="比較交期權重模式的結果")
    args = parser.parse_args()
    with dataset(args.archive) as (checker, _):
        compare(checker, args.out, args.balanced)


if __name__ == "__main__":
    main()

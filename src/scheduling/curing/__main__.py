"""Generate schedules and course KPI files from the original dataset."""
import argparse
import json
from pathlib import Path

from .course import dataset, export
from .decoder import Problem
from .search import solve


def main():
    parser = argparse.ArgumentParser(description="輪胎硫化多起點排程")
    parser.add_argument("--archive", type=Path, default=Path("data/輪胎智慧生產排程.zip"))
    parser.add_argument("--out", type=Path, default=Path("outputs/curing"))
    parser.add_argument("--iterations", type=int, default=360)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.iterations < 0:
        parser.error("--iterations 必須大於或等於 0")
    folder = args.out
    folder.mkdir(parents=True, exist_ok=True)
    with dataset(args.archive) as (checker, manual):
        data = checker.load_data()
        problem = Problem(checker, data)
        summary = {"manual": export(checker, data, manual, folder, "manual")}
        greedy, best, trace = solve(problem, args.iterations, args.seed)
        summary["greedy"] = export(checker, data, greedy.rows, folder, "greedy")
        summary["vns"] = export(checker, data, best.rows, folder, "vns")
        selected = "vns" if best.score < problem.score(manual) else "manual"
        report = dict(seed=args.seed, iterations=args.iterations, selected=selected,
                      kpi=summary, trace=trace)
        (folder / "comparison.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"建議採用 {selected}，完整結果位於 {folder.resolve()}")


if __name__ == "__main__":
    main()

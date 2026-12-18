"""Preview one strategy or compare all five without publishing a schedule."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from zipfile import BadZipFile

from .course import dataset, export
from .decoder import Problem
from .events import event_candidates, freeze
from .search import solve
from .stability import STRATEGIES, assignments, changes, objective_for, priority

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "outputs" / "curing"
ARCHIVE = ROOT / "data" / "輪胎智慧生產排程.zip"
EVENTS = tuple(f"E{i:02}" for i in range(1, 11))


@dataclass(frozen=True)
class PreviewContext:
    """Bound by the application. Only strategy is supplied by the model."""
    event: str | None = None
    base: Path | None = None
    seed: int = 42
    iterations: int = 120
    archive: Path = ARCHIVE
    run: str | None = None


def _error(code, message):
    return {"status": code, "message": message}


def _plan(checker, manual, ctx, strategy, batch=None):
    data = checker.load_data(event_id=ctx.event)
    event = data["events"][-1] if ctx.event else None
    at = event["t"] if event else 0
    previous = checker.read_schedule(ctx.base) if ctx.base else manual
    if not previous:
        return _error("missing_context", "基準班表為空。")
    if ctx.base:
        # Validate against the state BEFORE this event. New outages may invalidate it.
        i = EVENTS.index(ctx.event) + int(batch is not None) if event else 0
        prior = checker.load_data(event_id=EVENTS[i - 1] if i else None)
        errors, prior_kpi, _ = checker.check(prior, [r.copy() for r in previous])
        if errors:
            return _error("invalid_context", f"基準班表未通過前一階段檢核：{errors[0]['規則']}")
    if batch is not None:
        from .incidents import apply_batch
        event, impacts, failures, targets = apply_batch(checker, data, batch)
        at = event["t"]
    try:
        frozen = freeze(data, previous, event) if event else []
        if batch is not None:
            for failure in failures:
                frozen = freeze(data, frozen, failure)
            for oid in targets:
                booked = sum(r["qty"] for r in frozen if r["order"] == oid)
                if booked > data["orders"][oid]["qty"]:
                    return _error("no_valid_candidate", f"{oid} 已鎖定 {booked} 條，無法減至指定數量")
            conflicts, _, _ = checker.check(data, [r.copy() for r in frozen], previous, at)
            if conflicts:
                return _error("no_valid_candidate", "已開工批次衝突：" + conflicts[0]["說明"])
    except ValueError as exc:
        return _error("no_valid_candidate", str(exc))
    problem = Problem(checker, data, frozen, at)
    evaluate = objective_for(problem, previous, strategy)
    greedy, best, trace = solve(problem, ctx.iterations, ctx.seed, objective=evaluate)
    if event:
        candidates = event_candidates(checker, problem, previous, event, best.rows)
    else:
        candidates = [("沿用原排程", previous), ("VNS", best.rows), ("Greedy", greedy.rows)]
    base, time = (previous, at) if event else (None, None)
    for method, rows in sorted(candidates, key=lambda pair: evaluate(pair[1])):
        numbered = [dict(row, line=i) for i, row in enumerate(rows, 2)]
        errors, kpi, orders = checker.check(data, numbered, base, time)
        if not errors:
            break
    else:
        return _error("no_valid_candidate", "本輪沒有候選班表通過課程檢核。")

    before = assignments(previous)
    modified, added, imminent = changes(before, assignments(rows), at)
    digest = sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    result = dict(status="ok", strategy=strategy, event=ctx.event, method=method,
                  seed=ctx.seed, iterations=ctx.iterations, evaluated=len(trace),
                  modified_count=len(modified), imminent_count=len(imminent),
                  added_count=len(added), kpi=kpi, requires_confirmation=True,
                  base_sha256=digest, archive_sha256=sha256(Path(ctx.archive).read_bytes()).hexdigest())
    result["a_missed"] = int(((orders["優先等級"] == "A") & (orders["狀態"] != "準時")).sum())
    # Overall on-time rate can hide a missed deadline on the inserted order.
    if event and event["row"]["工單編號"]:
        target = event["row"]["工單編號"]
        matched = orders[orders["工單編號"] == target]
        if not matched.empty:
            result["event_order"] = matched.to_dict(orient="records")[0]
    if batch is not None:
        fingerprint = json.dumps([ctx.event, batch], sort_keys=True).encode()
        result.update(event="custom-" + sha256(fingerprint).hexdigest(),
                      at=batch["at"], base_event=ctx.event, impacts=impacts,
                      previous_kpi=prior_kpi, modified_orders=sorted(modified),
                      affected_orders=orders[orders["工單編號"].isin(targets)].to_dict("records"))
    if ctx.run:
        folder = OUTPUT / "strategies" / ctx.run / strategy
        folder.mkdir(exist_ok=False, parents=True)
        result["kpi"] = export(checker, data, rows, folder, "schedule", base, time, quiet=True)
        result["source"] = (folder / "schedule.csv").relative_to(ROOT).as_posix()
        (folder / "preview.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def preview_curing_schedule(context, /, *, strategy=None, **extra):
    """Return JSON-ready KPI data. Never apply a proposed plan automatically."""
    return _preview(context, strategy, extra)


def preview_custom_schedule(context, batch, /, *, strategy="balanced"):
    """context.event identifies the last course incident already in the baseline."""
    if not isinstance(batch, dict) or not isinstance(context, PreviewContext) or not context.base:
        return _error("missing_context", "自訂事件需要事件物件及基準班表")
    return _preview(context, strategy, {}, batch)


def _preview(context, strategy, extra, batch=None):
    if extra or strategy not in STRATEGIES:
        return _error("invalid_strategy", "僅接受一個支援的 strategy 代號。")
    if not isinstance(context, PreviewContext):
        return _error("missing_context", "須由應用程式提供 PreviewContext。")
    if context.event is not None and context.event not in EVENTS:
        return _error("invalid_context", "事件編號須為 E01 至 E10。")
    if context.event and not context.base:
        return _error("missing_context", "重排須提供事件發生前的班表。")
    if type(context.iterations) is not int or context.iterations < 0 or type(context.seed) is not int:
        return _error("invalid_context", "迭代上限須為非負整數，種子須為整數。")
    run = context.run
    if run is not None and (not isinstance(run, str) or run in ("", ".", "..") or Path(run).name != run):
        return _error("invalid_context", "run 須為單一資料夾名稱。")
    if run and (OUTPUT / "strategies" / run / strategy).exists():
        return _error("output_exists", "已有同名試算結果，請改用新的 run。")
    try:
        with dataset(context.archive) as (checker, manual):
            return _plan(checker, manual, context, strategy, batch)
    except FileExistsError:
        return _error("output_exists", "已有同名試算結果，請改用新的 run。")
    except FileNotFoundError:
        return _error("missing_context", "找不到資料集或基準班表。")
    except (ValueError, BadZipFile, SystemExit, IsADirectoryError) as exc:
        return _error("invalid_context", str(exc))


def recommend_previews(results):
    """Re-rank actual checked plans, keeping the generating strategy visible."""
    if not results or any(r.get("status") != "ok" or r["kpi"]["違規數"] for r in results):
        return _error("no_valid_candidate", "請提供已通過檢核的試算結果。")
    versions = {(r["event"], r["base_sha256"], r["archive_sha256"]) for r in results}
    if len(versions) != 1 or len({r["strategy"] for r in results}) != len(results):
        return _error("invalid_context", "需使用同一事件、資料集及基準班表，每個策略限一份。")

    def rank(result, preference):
        k = result["kpi"]
        metrics = (k["未排產條數"], result["a_missed"], k["工單數"] - k["準時工單數"],
                   k["延遲總時數"], k["換模次數"], k["首模報廢生胎重量kg_估計"], k["換線總分鐘"])
        key = priority(metrics, result["modified_count"], result["imminent_count"], preference)
        return key, result["strategy"] != preference, result["strategy"]

    selected = {}
    for preference in STRATEGIES:
        winner = min(results, key=lambda r: rank(r, preference))
        selected[preference] = winner["strategy"]
    return dict(status="ok", selected=selected, requires_confirmation=True)


def main():
    parser = argparse.ArgumentParser(description="硫化排程策略試算，事件模式需指定上一版班表")
    parser.add_argument("--strategy", required=True, choices=(*STRATEGIES, "all"))
    parser.add_argument("--event", choices=EVENTS)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--incidents", type=Path, help="自訂事件 JSON，此時 --event 表示已套用的最後一筆課程事件")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--iterations", type=int, default=120)
    parser.add_argument("--run", help="存入 outputs/curing/strategies/ 下的新目錄")
    args = vars(parser.parse_args())
    selection = args.pop("strategy")
    path = args.pop("incidents")
    if path and not args["base"]:
        parser.error("--incidents 必須指定 --base")
    try:
        batch = json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    ctx = PreviewContext(**args)
    strategies = STRATEGIES if selection == "all" else (selection,)
    results = []
    for strategy in strategies:
        result = (preview_custom_schedule(ctx, batch, strategy=strategy) if path
                  else preview_curing_schedule(ctx, strategy=strategy))
        print(json.dumps(result, ensure_ascii=False), flush=True)
        results.append(result)
    if any(r["status"] != "ok" for r in results):
        raise SystemExit(1)
    if selection == "all":
        recommendations = recommend_previews(results)
        if recommendations["status"] != "ok":
            parser.exit(1, recommendations["message"] + "\n")
        print(json.dumps(recommendations, ensure_ascii=False))
        if ctx.run:
            directory = OUTPUT / "strategies" / ctx.run
            for name, report in (("comparison", results), ("recommendations", recommendations)):
                with (directory / f"{name}.json").open("x", encoding="utf-8") as stream:
                    print(json.dumps(report, ensure_ascii=False, indent=2), file=stream)



if __name__ == "__main__":
    main()
